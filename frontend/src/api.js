const BASE = import.meta.env.VITE_API_URL || "http://127.0.0.1:8000/api";

async function request(path, options = {}) {
  const res = await fetch(`${BASE}${path}`, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  const text = await res.text();
  let body = {};
  try {
    body = text ? JSON.parse(text) : {};
  } catch {
    body = { raw: text };
  }
  if (!res.ok) {
    const message = body.error || body.detail || `Request failed (${res.status})`;
    throw new Error(typeof message === "string" ? message : JSON.stringify(message));
  }
  return body;
}

export const api = {
  health: () => request("/health"),
  listJunctions: () => request("/junctions/"),
  getJunction: (id) => request(`/junctions/${id}/`),
  createJunction: (name, initialAxis) =>
    request("/junctions/", {
      method: "POST",
      body: JSON.stringify({ name, initial_axis: initialAxis }),
    }),
  command: (id, command, direction) =>
    request(`/junctions/${id}/commands`, {
      method: "POST",
      body: JSON.stringify({ command, direction: direction || null }),
    }),
  vehicle: (id, payload) =>
    request(`/junctions/${id}/vehicles`, { method: "POST", body: JSON.stringify(payload) }),
  telemetry: (payload) =>
    request("/telemetry/events", { method: "POST", body: JSON.stringify(payload) }),
  controllerAck: (payload) =>
    request("/controller/ack", { method: "POST", body: JSON.stringify(payload) }),
  history: (id, filters = {}) => {
    const params = new URLSearchParams();
    if (filters.event_type) params.set("event_type", filters.event_type);
    if (filters.direction) params.set("direction", filters.direction);
    if (filters.mode) params.set("mode", filters.mode);
    params.set("limit", "100");
    const qs = params.toString();
    return request(`/junctions/${id}/history${qs ? `?${qs}` : ""}`);
  },
};

export default api;
