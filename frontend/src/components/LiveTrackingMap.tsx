import { useEffect, useRef } from "react";
import L from "leaflet";
import "leaflet/dist/leaflet.css";

function pinIcon(label: string, bg: string): L.DivIcon {
  return L.divIcon({
    className: "twiggy-map-pin",
    html: `<div style="display:flex;align-items:center;justify-content:center;min-width:28px;height:28px;padding:0 6px;border-radius:999px;background:${bg};color:#fff;font-size:11px;font-weight:600;font-family:var(--font-sans,system-ui);border:2px solid #fff;box-shadow:0 2px 8px rgba(0,0,0,0.28);white-space:nowrap;">${label}</div>`,
    iconSize: [28, 28],
    iconAnchor: [14, 14],
  });
}

export function LiveTrackingMap({
  pickupLat,
  pickupLng,
  destLat,
  destLng,
  partnerLat,
  partnerLng,
  restaurantName,
  partnerName,
  orderStatus,
}: {
  pickupLat: number;
  pickupLng: number;
  destLat: number;
  destLng: number;
  partnerLat: number | null;
  partnerLng: number | null;
  restaurantName: string;
  partnerName: string | null;
  orderStatus: string;
}) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<L.Map | null>(null);
  const layersRef = useRef<L.LayerGroup | null>(null);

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

    layersRef.current = L.layerGroup().addTo(map);
    mapRef.current = map;

    return () => {
      map.remove();
      mapRef.current = null;
      layersRef.current = null;
    };
  }, [pickupLat, pickupLng]);

  useEffect(() => {
    const map = mapRef.current;
    const group = layersRef.current;
    if (!map || !group) return;

    group.clearLayers();
    const pickup: [number, number] = [pickupLat, pickupLng];
    const dest: [number, number] = [destLat, destLng];

    // Simplified straight-line route (clearly disclosed — not turn-by-turn routing).
    L.polyline([pickup, dest], {
      color: "#C25934",
      weight: 3,
      opacity: 0.65,
      dashArray: "6 8",
    }).addTo(group);

    L.marker(pickup, { icon: pinIcon("R", "#1f2937") })
      .bindPopup(`Restaurant: ${restaurantName}`)
      .addTo(group);

    L.marker(dest, { icon: pinIcon("Home", "#15803d") })
      .bindPopup("Delivery destination")
      .addTo(group);

    const points: [number, number][] = [pickup, dest];

    if (
      partnerLat !== null &&
      partnerLng !== null &&
      orderStatus !== "CANCELLED" &&
      orderStatus !== "REJECTED"
    ) {
      const partner: [number, number] = [partnerLat, partnerLng];
      points.push(partner);
      L.marker(partner, { icon: pinIcon("🛵", "#C25934") })
        .bindPopup(`${partnerName || "Delivery partner"} (Simulated demo location)`)
        .addTo(group);
    }

    const bounds = L.latLngBounds(points);
    map.fitBounds(bounds.pad(0.28), { maxZoom: 15, animate: true });
  }, [pickupLat, pickupLng, destLat, destLng, partnerLat, partnerLng, restaurantName, partnerName, orderStatus]);

  return (
    <div
      className="relative overflow-hidden rounded-xl border"
      style={{ borderColor: "var(--border)", backgroundColor: "var(--bg-subtle)" }}
    >
      <div
        ref={containerRef}
        className="h-[300px] w-full sm:h-[360px]"
        aria-label="Simulated delivery tracking map"
      />
      <div
        className="flex flex-wrap items-center justify-between gap-2 border-t px-3 py-2 text-[11px]"
        style={{
          backgroundColor: "var(--surface)",
          borderColor: "var(--border)",
          color: "var(--ink-muted)",
        }}
      >
        <span>Simplified connecting line · Simulated demo location (not live GPS)</span>
        <div className="flex items-center gap-3">
          <span>
            <strong style={{ color: "#1f2937" }}>R</strong> Restaurant
          </span>
          <span>
            <strong style={{ color: "#C25934" }}>●</strong> Partner
          </span>
          <span>
            <strong style={{ color: "#15803d" }}>Home</strong> Destination
          </span>
        </div>
      </div>
    </div>
  );
}
