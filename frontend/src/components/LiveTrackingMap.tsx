import { useEffect, useMemo, useRef, useState } from "react";
import L from "leaflet";
import "leaflet/dist/leaflet.css";

function haversineKm(lat1: number, lng1: number, lat2: number, lng2: number): number {
  const rad = Math.PI / 180;
  const dLat = (lat2 - lat1) * rad;
  const dLng = (lng2 - lng1) * rad;
  const a =
    Math.sin(dLat / 2) ** 2 +
    Math.cos(lat1 * rad) * Math.cos(lat2 * rad) * Math.sin(dLng / 2) ** 2;
  return 6371 * 2 * Math.atan2(Math.sqrt(a), Math.sqrt(Math.max(0, 1 - a)));
}

function buildFallbackWaypoints(
  pLat: number,
  pLng: number,
  dLat: number,
  dLng: number
): [number, number][] {
  const dlat = dLat - pLat;
  const dlng = dLng - pLng;
  const distDeg = Math.hypot(dlat, dlng);
  if (distDeg <= 1e-6) return [[pLat, pLng], [dLat, dLng]];
  const offset = Math.min(0.015, distDeg * 0.16);
  const cLat = (pLat + dLat) / 2 + (-dlng / distDeg) * offset;
  const cLng = (pLng + dLng) / 2 + (dlat / distDeg) * offset;
  const pts: [number, number][] = [];
  for (let i = 0; i <= 10; i++) {
    const t = i / 10;
    const omt = 1 - t;
    pts.push([
      omt * omt * pLat + 2 * omt * t * cLat + t * t * dLat,
      omt * omt * pLng + 2 * omt * t * cLng + t * t * dLng,
    ]);
  }
  return pts;
}

function samplePolyline(waypoints: [number, number][], fraction: number): [number, number] {
  if (waypoints.length === 0) return [0, 0];
  if (waypoints.length === 1) return waypoints[0];
  const f = Math.max(0, Math.min(1, fraction));
  const scaled = f * (waypoints.length - 1);
  const idx = Math.min(waypoints.length - 2, Math.floor(scaled));
  const localT = scaled - idx;
  const [aLat, aLng] = waypoints[idx];
  const [bLat, bLng] = waypoints[idx + 1];
  return [aLat + (bLat - aLat) * localT, aLng + (bLng - aLng) * localT];
}

function pinIcon(label: string, bg: string, pulse = false): L.DivIcon {
  const ring = pulse ? `box-shadow:0 0 0 6px rgba(194,89,52,0.22),0 2px 10px rgba(0,0,0,0.28);` : `box-shadow:0 2px 8px rgba(0,0,0,0.28);`;
  return L.divIcon({
    className: "twiggy-map-pin",
    html: `<div style="display:flex;align-items:center;justify-content:center;min-width:30px;height:30px;padding:0 7px;border-radius:999px;background:${bg};color:#fff;font-size:11px;font-weight:700;font-family:var(--font-sans,system-ui);border:2px solid #fff;${ring}white-space:nowrap;">${label}</div>`,
    iconSize: [30, 30],
    iconAnchor: [15, 15],
  });
}

export function LiveTrackingMap({
  pickupLat,
  pickupLng,
  destLat,
  destLng,
  partnerLat,
  partnerLng,
  routeWaypoints,
  restaurantName,
  partnerName,
  orderStatus,
  deliveryStatus,
  destinationIsApproximate = false,
  isLiveGps = false,
  backendProgressPercent = 0,
  onVisualProgress,
}: {
  pickupLat: number;
  pickupLng: number;
  destLat: number;
  destLng: number;
  partnerLat: number | null;
  partnerLng: number | null;
  routeWaypoints?: [number, number][];
  restaurantName: string;
  partnerName: string | null;
  orderStatus: string;
  deliveryStatus?: string | null;
  destinationIsApproximate?: boolean;
  isLiveGps?: boolean;
  backendProgressPercent?: number;
  onVisualProgress?: (info: { progressPercent: number; remainingKm: number; etaMin: number; etaMax: number }) => void;
}) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<L.Map | null>(null);
  const staticGroupRef = useRef<L.LayerGroup | null>(null);
  const courierMarkerRef = useRef<L.Marker | null>(null);
  const fittedOnceRef = useRef(false);
  const progressRef = useRef(0);
  const [visualPct, setVisualPct] = useState(0);

  const waypoints = useMemo<[number, number][]>(() => {
    if (routeWaypoints && routeWaypoints.length >= 2) return routeWaypoints;
    return buildFallbackWaypoints(pickupLat, pickupLng, destLat, destLng);
  }, [routeWaypoints, pickupLat, pickupLng, destLat, destLng]);

  const isTerminalNeg = orderStatus === "CANCELLED" || orderStatus === "REJECTED";
  const isDelivered = orderStatus === "DELIVERED" || deliveryStatus === "DELIVERED";
  const isInTransit =
    !isTerminalNeg &&
    !isDelivered &&
    (orderStatus === "OUT_FOR_DELIVERY" || deliveryStatus === "IN_TRANSIT");

  // Initialize Leaflet map once.
  useEffect(() => {
    if (!containerRef.current || mapRef.current) return;
    const map = L.map(containerRef.current, {
      zoomControl: true,
      scrollWheelZoom: false,
    }).setView([pickupLat, pickupLng], 13);

    L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
      attribution: "&copy; OpenStreetMap contributors",
      maxZoom: 18,
    }).addTo(map);

    staticGroupRef.current = L.layerGroup().addTo(map);
    mapRef.current = map;

    return () => {
      map.remove();
      mapRef.current = null;
      staticGroupRef.current = null;
      courierMarkerRef.current = null;
      fittedOnceRef.current = false;
    };
  }, [pickupLat, pickupLng]);

  // Draw static route polyline + restaurant & destination markers.
  useEffect(() => {
    const map = mapRef.current;
    const group = staticGroupRef.current;
    if (!map || !group) return;

    group.clearLayers();
    const pickup: [number, number] = [pickupLat, pickupLng];
    const dest: [number, number] = [destLat, destLng];

    // Background halo + dashed curved simulated route.
    L.polyline(waypoints, {
      color: "#C25934",
      weight: 5,
      opacity: 0.16,
    }).addTo(group);

    L.polyline(waypoints, {
      color: "#C25934",
      weight: 3,
      opacity: 0.78,
      dashArray: "7 8",
    }).addTo(group);

    L.marker(pickup, { icon: pinIcon("R", "#1f2937") })
      .bindPopup(`Restaurant: ${restaurantName}`)
      .addTo(group);

    const homeLabel = destinationIsApproximate ? "Approx" : "Home";
    const homeColor = destinationIsApproximate ? "#b45309" : "#15803d";
    L.marker(dest, { icon: pinIcon(homeLabel, homeColor) })
      .bindPopup(
        destinationIsApproximate
          ? "Approximate city-centre fallback (unconfirmed)"
          : "Confirmed delivery destination"
      )
      .addTo(group);

    if (!fittedOnceRef.current) {
      const bounds = L.latLngBounds(waypoints);
      map.fitBounds(bounds.pad(0.28), { maxZoom: 15, animate: false });
      fittedOnceRef.current = true;
    }
  }, [pickupLat, pickupLng, destLat, destLng, waypoints, restaurantName, destinationIsApproximate]);

  // Animate courier smoothly along route waypoints (never backwards, never creates fake backend state).
  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;

    if (isTerminalNeg) {
      if (courierMarkerRef.current) {
        courierMarkerRef.current.remove();
        courierMarkerRef.current = null;
      }
      return;
    }

    const ensureMarker = (pos: [number, number], pulse: boolean) => {
      if (!courierMarkerRef.current) {
        courierMarkerRef.current = L.marker(pos, {
          icon: pinIcon("🛵", "#C25934", pulse),
          zIndexOffset: 500,
        })
          .bindPopup(
            `${partnerName || "Delivery partner"} (${isLiveGps ? "Live courier GPS" : "Simulated demo tracking"})`
          )
          .addTo(map);
      } else {
        courierMarkerRef.current.setLatLng(pos);
        courierMarkerRef.current.setIcon(pinIcon("🛵", "#C25934", pulse));
      }
    };

    // Delivered -> pin strictly at exact destination (100%) and stop.
    if (isDelivered) {
      progressRef.current = 1;
      setVisualPct(100);
      ensureMarker([destLat, destLng], false);
      return;
    }

    // Real GPS mode -> reflect ONLY authoritative device coordinates, zero synthetic drift.
    if (isLiveGps && partnerLat !== null && partnerLng !== null) {
      ensureMarker([partnerLat, partnerLng], isInTransit);
      const remKm = haversineKm(partnerLat, partnerLng, destLat, destLng);
      const travel = Math.max(1, Math.ceil((remKm / 22) * 60));
      onVisualProgress?.({
        progressPercent: backendProgressPercent,
        remainingKm: Number(remKm.toFixed(2)),
        etaMin: travel,
        etaMax: travel + 4,
      });
      return;
    }

    // Pre-transit assigned/picked-up -> place courier at pickup/partner coords.
    if (!isInTransit) {
      if (partnerLat !== null && partnerLng !== null) {
        const startPos: [number, number] =
          deliveryStatus === "PICKED_UP" ? [pickupLat, pickupLng] : [partnerLat, partnerLng];
        ensureMarker(startPos, false);
      }
      return;
    }

    // IN_TRANSIT simulated demo animation: glide smoothly & monotonically forward along waypoints.
    const floorFrac = Math.max(progressRef.current, Math.min(0.95, backendProgressPercent / 100));
    progressRef.current = floorFrac;
    const prefersReduced =
      typeof window !== "undefined" &&
      window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;

    if (prefersReduced) {
      const pos = samplePolyline(waypoints, floorFrac);
      ensureMarker(pos, false);
      setVisualPct(Math.round(floorFrac * 100));
      return;
    }

    ensureMarker(samplePolyline(waypoints, floorFrac), true);
    let lastEmit = 0;

    // Gentle deterministic visual preview glide: +~1.6% per second up to 96% (stops short of
    // 100% until backend confirms DELIVERED). Never moves backwards.
    const timer = window.setInterval(() => {
      const next = Math.min(0.96, progressRef.current + 0.016);
      progressRef.current = next;
      const pos = samplePolyline(waypoints, next);
      ensureMarker(pos, true);
      const now = Date.now();
      if (now - lastEmit > 600) {
        lastEmit = now;
        const pct = Math.round(next * 100);
        setVisualPct(pct);
        const remKm = haversineKm(pos[0], pos[1], destLat, destLng);
        const travel = Math.max(1, Math.ceil((remKm / 22) * 60));
        onVisualProgress?.({
          progressPercent: pct,
          remainingKm: Number(remKm.toFixed(2)),
          etaMin: travel,
          etaMax: travel + 4,
        });
      }
      if (next >= 0.96) {
        window.clearInterval(timer);
      }
    }, 500);

    return () => window.clearInterval(timer);
  }, [
    isTerminalNeg,
    isDelivered,
    isInTransit,
    isLiveGps,
    deliveryStatus,
    partnerLat,
    partnerLng,
    pickupLat,
    pickupLng,
    destLat,
    destLng,
    waypoints,
    partnerName,
    backendProgressPercent,
    onVisualProgress,
  ]);

  return (
    <div
      className="relative z-0 isolate overflow-hidden rounded-xl border"
      style={{ borderColor: "var(--border)", backgroundColor: "var(--bg-subtle)" }}
    >
      <div
        ref={containerRef}
        className="relative z-0 isolate h-[320px] w-full overflow-hidden sm:h-[380px]"
        aria-label={isLiveGps ? "Live delivery tracking map" : "Simulated demo delivery tracking map"}
      />
      <div
        className="flex flex-wrap items-center justify-between gap-2 border-t px-3 py-2 text-[11px]"
        style={{
          backgroundColor: "var(--surface)",
          borderColor: "var(--border)",
          color: "var(--ink-muted)",
        }}
      >
        <span>
          {isLiveGps
            ? "Live courier GPS · Straight-line preview"
            : `SIMULATED DEMO TRACKING · Simulated route (not real road routing)${isInTransit ? ` · ${visualPct}%` : ""}`}
        </span>
        <div className="flex flex-wrap items-center gap-3">
          <span>
            <strong style={{ color: "#1f2937" }}>R</strong> Restaurant
          </span>
          <span>
            <strong style={{ color: "#C25934" }}>🛵</strong> Courier
          </span>
          <span>
            <strong style={{ color: destinationIsApproximate ? "#b45309" : "#15803d" }}>
              {destinationIsApproximate ? "Approx" : "Home"}
            </strong>{" "}
            {destinationIsApproximate ? "Unconfirmed" : "Destination"}
          </span>
        </div>
      </div>
    </div>
  );
}
