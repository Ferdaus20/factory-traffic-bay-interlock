import { useCallback, useEffect, useRef, useState } from "react";
import api from "./api";
import "./App.css";

const DIRECTIONS = ["NORTH", "SOUTH", "EAST", "WEST"];
const VEHICLE_TYPES = ["EMERGENCY", "TRUCK", "FORKLIFT", "EMPLOYEE_VEHICLE"];
const SIGNAL_COLORS = { GREEN: "#22a06b", YELLOW: "#e8a100", RED: "#d43d2a" };

function Lamp({ signal, label }) {
  return (
      <div className="lamp-box">
      <span
          className="lamp"
          style={{ backgroundColor: SIGNAL_COLORS[signal] || "#888" }}
          title={signal}
      />
        <span className="lamp-label">
        {label}: {signal}
      </span>
      </div>
  );
}

function SignalsPanel({ title, signals }) {
  if (!signals) return null;
  return (
      <div className="signals-panel">
        <h3>{title}</h3>
        <div className="signals-grid">
          {DIRECTIONS.map((d) => (
              <Lamp key={d} signal={signals[d]} label={d} />
          ))}
        </div>
      </div>
  );
}

function IntersectionDiagram({ signals, phase }) {
  if (!signals) return null;
  return (
      <div className="intersection" aria-label={`Intersection, phase ${phase}`}>
        <div className="corner" />
        <div className="arm">
          NORTH
          <span className="lamp" style={{ backgroundColor: SIGNAL_COLORS[signals.NORTH] || "#888" }} />
          {signals.NORTH}
        </div>
        <div className="corner" />
        <div className="arm">
          WEST
          <span className="lamp" style={{ backgroundColor: SIGNAL_COLORS[signals.WEST] || "#888" }} />
          {signals.WEST}
        </div>
        <div className="centre">JUNCTION<br />{phase}</div>
        <div className="arm">
          EAST
          <span className="lamp" style={{ backgroundColor: SIGNAL_COLORS[signals.EAST] || "#888" }} />
          {signals.EAST}
        </div>
        <div className="corner" />
        <div className="arm">
          SOUTH
          <span className="lamp" style={{ backgroundColor: SIGNAL_COLORS[signals.SOUTH] || "#888" }} />
          {signals.SOUTH}
        </div>
        <div className="corner" />
      </div>
  );
}

let eventCounter = 0;
function nextEventId() {
  eventCounter += 1;
  return `ui-${Date.now()}-${eventCounter}`;
}

export default function App() {
  const [junctions, setJunctions] = useState([]);
  const [selectedId, setSelectedId] = useState(null);
  const [junction, setJunction] = useState(null);
  const [history, setHistory] = useState([]);
  const [filters, setFilters] = useState({ event_type: "", direction: "", mode: "" });
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const [vehicleType, setVehicleType] = useState("TRUCK");
  const [vehicleDirection, setVehicleDirection] = useState("NORTH");
  const [vehicleId, setVehicleId] = useState("TRK-101");
  const [manualDirection, setManualDirection] = useState("EAST");
  const [newJunctionName, setNewJunctionName] = useState("Junction B");
  const [newJunctionAxis, setNewJunctionAxis] = useState("NS");
  const [stressResult, setStressResult] = useState("");
  const selectedIdRef = useRef(selectedId);
  selectedIdRef.current = selectedId;
  const filtersRef = useRef(filters);
  filtersRef.current = filters;

  const refresh = useCallback(async () => {
    try {
      const list = await api.listJunctions();
      setJunctions(list);
      if (list.length > 0) {
        const id = selectedIdRef.current || list[0].id;
        if (!selectedIdRef.current) setSelectedId(id);
        const detail = await api.getJunction(id);
        setJunction(detail);
        const hist = await api.history(id, filtersRef.current);
        setHistory(hist);
      }
      setError("");
    } catch (err) {
      setError(`Backend offline or unreachable: ${err.message}. Is the Django server running on http://127.0.0.1:8000 ?`);
    } finally {
      setLoading(false);
    }
  }, []);

  // Poll every 2s — no page reload. Polling (not WebSocket) by design:
  // see README section 5.
  useEffect(() => {
    refresh();
    const timer = setInterval(refresh, 2000);
    return () => clearInterval(timer);
  }, [refresh]);

  useEffect(() => {
    if (selectedId) refresh();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedId, filters]);

  async function runAction(label, fn) {
    setBusy(true);
    setNotice("");
    setError("");
    try {
      const result = await fn();
      setNotice(`${label}: ${result?.message || "done"}`);
      await refresh();
      return result;
    } catch (err) {
      setError(`${label} rejected: ${err.message}`);
      return null;
    } finally {
      setBusy(false);
    }
  }

  async function sendVehicle(eventType) {
    if (!junction) return;
    await runAction(`${eventType === "VEHICLE_ARRIVED" ? "Arrival" : "Clearance"} ${vehicleId}`, () =>
        api.telemetry({
          event_id: nextEventId(),
          vehicle_id: vehicleId,
          vehicle_type: vehicleType,
          event_type: eventType,
          direction: vehicleDirection,
          sequence_no: Math.floor(Date.now() / 1000),
          junction_id: junction.id,
        })
    );
  }

  async function stressTest() {
    if (!junction) return;
    setBusy(true);
    setStressResult("Running…");
    const steps = [];
    try {
      // 4–5 rapid, overlapping events: truck + forklift + emergency +
      // manual override, fired without waiting for the state machine
      // to settle — this is what exposes race-condition handling.
      const fired = [
        api.telemetry({ event_id: nextEventId(), vehicle_id: "TRK-900", vehicle_type: "TRUCK", event_type: "VEHICLE_ARRIVED", direction: "NORTH", sequence_no: 100, junction_id: junction.id }),
        api.telemetry({ event_id: nextEventId(), vehicle_id: "FL-900", vehicle_type: "FORKLIFT", event_type: "VEHICLE_ARRIVED", direction: "EAST", sequence_no: 101, junction_id: junction.id }),
        api.telemetry({ event_id: nextEventId(), vehicle_id: "AMB-900", vehicle_type: "EMERGENCY", event_type: "VEHICLE_ARRIVED", direction: "WEST", sequence_no: 102, junction_id: junction.id }),
        api.command(junction.id, "MANUAL_GREEN_REQUEST", "EAST"),
        api.controllerAck({ status: "ACK", junction_id: junction.id }),
      ];
      const results = await Promise.allSettled(fired);
      results.forEach((r, i) => steps.push(`event ${i + 1}: ${r.status}`));
      await refresh();
      const after = await api.getJunction(junction.id);
      steps.push(`final mode: ${after.mode}, phase: ${after.phase}`);
      steps.push(`queues: N=${after.queues.NORTH} S=${after.queues.SOUTH} E=${after.queues.EAST} W=${after.queues.WEST}`);
      setStressResult(steps.join(" • "));
    } catch (err) {
      setStressResult(`Stress test error: ${err.message}`);
    } finally {
      setBusy(false);
    }
  }

  const transitioning =
      junction && (junction.phase === "NS_YELLOW" || junction.phase === "EW_YELLOW" || junction.phase === "ALL_RED");
  const desiredVsActualMatch =
      junction && JSON.stringify(junction.desired_signals) === JSON.stringify(junction.actual_signals);

  return (
      <div className="app">
        <header>
          <h1>Factory Traffic &amp; Bay Interlock — Operator Console</h1>
          <p>CSI Smart Tech assessment · live data from the Django API, polling every 2 s</p>
        </header>

        {error && <div className="banner error">{error}</div>}
        {notice && <div className="banner ok">{notice}</div>}
        {loading && <p>Loading junctions…</p>}

        <section className="card">
          <h2>Junction</h2>
          <div className="seg">
            <span className="seg-label">Select:</span>
            {junctions.map((j) => (
                <button key={j.id} type="button" disabled={busy} className={selectedId === j.id ? "active" : ""} onClick={() => setSelectedId(j.id)}>{j.name}</button>
            ))}
          </div>
          <div className="row">
            <input value={newJunctionName} onChange={(e) => setNewJunctionName(e.target.value)} placeholder="New junction name" />
            <button
                disabled={busy || !newJunctionName.trim()}
                onClick={() => runAction("Create junction", async () => {
                  const created = await api.createJunction(newJunctionName.trim(), newJunctionAxis);
                  setSelectedId(created.id);
                  return { message: `${created.name} created` };
                })}
            >
              Create junction
            </button>
          </div>
          <div className="seg">
            <span className="seg-label">Initial axis:</span>
            {["NS", "EW"].map((a) => (
                <button key={a} type="button" disabled={busy} className={newJunctionAxis === a ? "active" : ""} onClick={() => setNewJunctionAxis(a)}>{a}</button>
            ))}
          </div>
        </section>

        {junction && (
            <>
              <section className="card">
                <h2>
                  {junction.name} — {junction.mode}
                  {transitioning && <span className="badge">transitioning…</span>}
                  {junction.mode === "DEGRADED" && <span className="badge danger">DEGRADED / FAIL-SAFE</span>}
                </h2>
                <p className="mode-line">
                  Phase: <strong>{junction.phase}</strong> · Controller: <strong>{junction.controller_status}</strong> ·{" "}
                  Desired vs actual: <strong>{desiredVsActualMatch ? "match" : "DIVERGED"}</strong>
                  {junction.pending_axis && <> · Next axis: <strong>{junction.pending_axis}</strong></>}
                  {junction.manual_direction && <> · Manual: <strong>{junction.manual_direction}</strong> until {junction.manual_expires_at}</>}
                  {junction.emergency_direction && <> · Emergency: <strong>{junction.emergency_direction}</strong></>}
                </p>
                <IntersectionDiagram signals={junction.actual_signals} phase={junction.phase} />
                <div className="signals-row">
                  <SignalsPanel title="Desired signals" signals={junction.desired_signals} />
                  <SignalsPanel title="Actual signals (controller)" signals={junction.actual_signals} />
                </div>
                <h3>Queues</h3>
                <p className="mode-line">
                  Axis scores — NS: <strong>{junction.scores ? junction.scores.NS.toFixed(1) : "—"}</strong> · EW: <strong>{junction.scores ? junction.scores.EW.toFixed(1) : "—"}</strong> (higher score gets GREEN next)
                </p>
                <div className="queues">
                  {DIRECTIONS.map((d) => (
                      <div key={d} className="queue-box">
                        <strong>{d}</strong>
                        <span className="queue-count">{junction.queues?.[d] ?? 0}</span>
                      </div>
                  ))}
                </div>
              </section>

              <section className="card">
                <h2>Operator Control &amp; Simulation</h2>
                <div className="row">
                  <input value={vehicleId} onChange={(e) => setVehicleId(e.target.value)} placeholder="Vehicle ID" />
                  <button disabled={busy} onClick={() => sendVehicle("VEHICLE_ARRIVED")}>Vehicle arrived</button>
                  <button disabled={busy} onClick={() => sendVehicle("VEHICLE_CLEARED")}>Vehicle cleared</button>
                </div>
                <div className="seg">
                  <span className="seg-label">Vehicle type:</span>
                  {VEHICLE_TYPES.map((t) => (
                      <button key={t} type="button" disabled={busy} className={vehicleType === t ? "active" : ""} onClick={() => setVehicleType(t)}>{t}</button>
                  ))}
                </div>
                <div className="seg">
                  <span className="seg-label">Direction:</span>
                  {DIRECTIONS.map((d) => (
                      <button key={d} type="button" disabled={busy} className={vehicleDirection === d ? "active" : ""} onClick={() => setVehicleDirection(d)}>{d}</button>
                  ))}
                </div>
                <div className="seg">
                  <span className="seg-label">Manual GREEN for:</span>
                  {DIRECTIONS.map((d) => (
                      <button key={d} type="button" disabled={busy} className={manualDirection === d ? "active" : ""} onClick={() => setManualDirection(d)}>{d}</button>
                  ))}
                </div>
                <div className="row">
                  <button disabled={busy} className="danger-btn" onClick={() => runAction("Emergency preemption", () => api.command(junction.id, "EMERGENCY_PREEMPT", vehicleDirection))}>
                    Emergency vehicle ({vehicleDirection})
                  </button>
                  <button disabled={busy || transitioning} onClick={() => runAction("Manual override", () => api.command(junction.id, "MANUAL_GREEN_REQUEST", manualDirection))}>
                    Manual GREEN {manualDirection} (120 s)
                  </button>
                  <button disabled={busy} onClick={() => runAction("Return to automatic", () => api.command(junction.id, "RETURN_TO_AUTOMATIC"))}>
                    Return to automatic
                  </button>
                </div>
                <div className="row">
                  <button disabled={busy} onClick={() => runAction("Controller ACK", () => api.controllerAck({ status: "ACK", junction_id: junction.id }))}>Controller ACK</button>
                  <button disabled={busy} onClick={() => runAction("Controller NACK", () => api.controllerAck({ status: "NACK", junction_id: junction.id }))}>Controller NACK</button>
                  <button disabled={busy} onClick={() => runAction("Controller OFFLINE", () => api.controllerAck({ status: "OFFLINE", junction_id: junction.id }))}>Controller OFFLINE</button>
                  <button disabled={busy} onClick={() => runAction("Delayed ACK (6 s)", () => api.controllerAck({ status: "ACK", delay_ms: 6000, junction_id: junction.id }))}>Delayed ACK 6 s</button>
                </div>
                <div className="row">
                  <button disabled={busy} onClick={stressTest}>Concurrent Stress Test</button>
                  {stressResult && <span className="stress-result">{stressResult}</span>}
                </div>
                {transitioning && <p className="hint">Signal transition in progress — manual buttons are disabled until it clears.</p>}
              </section>

              <section className="card">
                <h2>Audit &amp; Event History</h2>
                <div className="seg">
                  <span className="seg-label">Event type:</span>
                  <button type="button" className={`small ${filters.event_type === "" ? "active" : ""}`} onClick={() => setFilters({ ...filters, event_type: "" })}>All</button>
                  {["VEHICLE_ARRIVED", "VEHICLE_CLEARED", "MANUAL_GREEN_REQUEST", "EMERGENCY_PREEMPT", "RETURN_TO_AUTOMATIC", "CONTROLLER_ACK", "CONTROLLER_NACK", "CONTROLLER_OFFLINE", "CONTROLLER_TIMEOUT", "PHASE_CHANGE", "SCHEDULED_SWITCH", "MANUAL_EXPIRED", "MANUAL_SUSPENDED", "DEGRADED", "RECOVERED", "RECOVERY", "JUNCTION_CREATED", "QUEUE_UNDERFLOW_BLOCKED"].map((t) => (
                      <button key={t} type="button" className={`small ${filters.event_type === t ? "active" : ""}`} onClick={() => setFilters({ ...filters, event_type: t })}>{t}</button>
                  ))}
                </div>
                <div className="seg">
                  <span className="seg-label">Direction:</span>
                  <button type="button" className={filters.direction === "" ? "active" : ""} onClick={() => setFilters({ ...filters, direction: "" })}>All</button>
                  {DIRECTIONS.map((d) => (
                      <button key={d} type="button" className={filters.direction === d ? "active" : ""} onClick={() => setFilters({ ...filters, direction: d })}>{d}</button>
                  ))}
                </div>
                <div className="seg">
                  <span className="seg-label">Mode:</span>
                  <button type="button" className={filters.mode === "" ? "active" : ""} onClick={() => setFilters({ ...filters, mode: "" })}>All</button>
                  {["AUTOMATIC", "MANUAL", "EMERGENCY", "DEGRADED"].map((m) => (
                      <button key={m} type="button" className={filters.mode === m ? "active" : ""} onClick={() => setFilters({ ...filters, mode: m })}>{m}</button>
                  ))}
                </div>
                <table>
                  <thead>
                  <tr><th>Time</th><th>Event</th><th>Direction</th><th>Mode</th><th>Message</th></tr>
                  </thead>
                  <tbody>
                  {history.map((h) => (
                      <tr key={h.id}>
                        <td>{new Date(h.created_at).toLocaleTimeString()}</td>
                        <td>{h.event_type}</td>
                        <td>{h.direction || "—"}</td>
                        <td>{h.mode || "—"}</td>
                        <td>{h.message}</td>
                      </tr>
                  ))}
                  {history.length === 0 && (
                      <tr><td colSpan="5">No events match these filters.</td></tr>
                  )}
                  </tbody>
                </table>
              </section>
            </>
        )}
      </div>
  );
}