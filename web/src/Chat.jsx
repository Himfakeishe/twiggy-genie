import { useEffect, useRef, useState } from "react";
import { api, stream } from "./api.js";
import { useVoice } from "./voice.js";

const IDEAS = [
  "Something spicy under ₹300 that arrives in 30 minutes",
  "Kuch halka sa khana hai, jaldi",
  "Dessert under ₹150",
];

const STEP_NAMES = {
  search_restaurants: "Searched the menu", get_menu: "Opened a menu", add_to_cart: "Added to cart",
  update_cart_item: "Changed the cart", view_cart: "Looked at the cart", preview_order: "Prepared the bill",
  place_order: "Placed the order", track_order: "Checked the order", cancel_order: "Cancelled the order",
};

// A Genie answer is a list of parts: text, tool steps, a bill, an order.
function addEvent(parts, event) {
  const last = parts.at(-1);
  switch (event.type) {
    case "text":
      return last?.kind === "text"
        ? [...parts.slice(0, -1), { ...last, text: last.text + event.text }]
        : [...parts, { kind: "text", text: event.text }];
    case "restart": // the model failed halfway and another one takes over: drop the unfinished text
      return last?.kind === "text" ? parts.slice(0, -1) : parts;
    case "tool_start":
      return [...parts, { kind: "step", ...event }];
    case "tool_end": {
      const next = parts.map((p) => (p.kind === "step" && p.id === event.id ? { ...p, ...event, finished: true } : p));
      if (event.ok && event.tool === "preview_order") next.push({ kind: "bill", bill: event.result });
      if (event.ok && event.tool === "place_order") next.push({ kind: "order", order: event.result });
      return next;
    }
    case "error":
      return [...parts, { kind: "error", text: event.message }];
    default:
      return parts;
  }
}

export default function Chat({ onCartChange }) {
  const [turns, setTurns] = useState([]);
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  const conversation = useRef(null);
  const end = useRef(null);
  const voice = useVoice((heard) => send(heard));

  useEffect(() => {
    end.current?.scrollIntoView({ block: "end" });
  }, [turns]);

  async function send(text) {
    if (!text.trim() || busy) return;
    setBusy(true);
    setDraft("");
    let parts = [];
    const show = () => setTurns((all) => [...all.slice(0, -1), { from: "genie", parts }]);
    setTurns((all) => [...all, { from: "user", text }, { from: "genie", parts }]);
    try {
      const body = { message: text, conversation_id: conversation.current };
      await stream("/api/chat", { method: "POST", body }, (event) => {
        if (event.type === "start") conversation.current = event.conversation_id;
        parts = addEvent(parts, event);
        show();
        if (event.type === "tool_end") onCartChange();
      });
      voice.say(parts.filter((p) => p.kind === "text").at(-1)?.text);
    } catch (error) {
      parts = [...parts, { kind: "error", text: error.message }];
      show();
    }
    setBusy(false);
  }

  return (
    <main className="chat">
      <div className="turns" aria-live="polite">
        {turns.length === 0 && (
          <div className="empty">
            <h1>What are you hungry for?</h1>
            {IDEAS.map((idea) => <button key={idea} onClick={() => send(idea)}>{idea}</button>)}
          </div>
        )}
        {turns.map((turn, i) =>
          turn.from === "user" ? <p key={i} className="user">{turn.text}</p> : (
            <div key={i} className="genie">
              {turn.parts.map((part, j) => (
                <Part key={j} part={part} onYes={i === turns.length - 1 && !busy ? () => send("Yes") : null} />
              ))}
              {busy && i === turns.length - 1 && turn.parts.at(-1)?.kind !== "text" && <p className="thinking">Thinking…</p>}
            </div>
          ))}
        <div ref={end} />
      </div>
      <form className="ask" onSubmit={(event) => { event.preventDefault(); send(draft); }}>
        {voice.supported && (
          <button type="button" className="quiet" aria-pressed={voice.listening} onClick={voice.toggle}>
            {voice.listening ? "Listening…" : "Speak"}
          </button>
        )}
        <input value={draft} onChange={(event) => setDraft(event.target.value)} maxLength="1000"
          placeholder="Tell Genie what you want" aria-label="Message" />
        <button className="main" disabled={busy || !draft.trim()}>Send</button>
      </form>
    </main>
  );
}

function Part({ part, onYes }) {
  if (part.kind === "text") return <p>{part.text.replaceAll("**", "")}</p>;
  if (part.kind === "error") return <p className="error" role="alert">{part.text}</p>;
  if (part.kind === "bill") return <Bill bill={part.bill} onYes={onYes} />;
  if (part.kind === "order") return <OrderCard first={part.order} />;
  return (
    <details className={part.finished && !part.ok ? "step refused" : "step"}>
      <summary>
        {part.finished && !part.ok ? `Not done: ${STEP_NAMES[part.tool].toLowerCase()}` : STEP_NAMES[part.tool]}
        <small>{part.finished ? `${part.ms} ms` : "working…"}</small>
      </summary>
      <pre>{part.tool} {JSON.stringify(part.args)}{"\n"}
        {typeof part.result === "string" ? part.result : JSON.stringify(part.result, null, 1)}</pre>
    </details>
  );
}

function Bill({ bill, onYes }) {
  const { cart } = bill;
  return (
    <section className="card">
      <h2>{cart.restaurant_name}</h2>
      <ul className="lines">
        {cart.items.map((i) => <li key={i.dish_id}><span>{i.quantity} × {i.name}</span><span>₹{i.line_total}</span></li>)}
        <li className="total"><span>Total</span><span>₹{cart.total}</span></li>
      </ul>
      <p>About {cart.eta_minutes} min to {bill.delivery_address}</p>
      {bill.warnings.length > 0 && <p className="warning">{bill.needs_second_confirmation
        ? "Above ₹2,000, so Genie will ask you twice." : "This is above your usual budget."}</p>}
      {onYes && <button className="main" onClick={onYes}>Yes, order this</button>}
    </section>
  );
}

const STAGES = { PLACED: "Placed", ACCEPTED: "Accepted", PREPARING: "Cooking", OUT_FOR_DELIVERY: "On the way", DELIVERED: "Delivered" };

function OrderCard({ first }) {
  const [order, setOrder] = useState(first);
  const [error, setError] = useState("");
  const path = `/api/orders/${first.order_id}`;

  useEffect(() => {
    const stop = new AbortController();
    stream(`${path}/live`, { signal: stop.signal }, setOrder).catch(() => {});
    return () => stop.abort();
  }, [path]);

  const reached = Object.keys(STAGES).indexOf(order.status);
  return (
    <section className="card">
      <h2>{order.restaurant_name}, ₹{order.total}</h2>
      {order.status === "CANCELLED" ? <p className="warning">Cancelled</p> : (
        <ol className="stages">
          {Object.values(STAGES).map((label, i) => (
            <li key={label} className={i <= reached ? "reached" : ""} aria-current={i === reached ? "step" : undefined}>{label}</li>
          ))}
        </ol>
      )}
      <small>{order.order_id}</small>
      {order.can_cancel && (
        <button className="quiet" onClick={() => api(`${path}/cancel`, { method: "POST" }).then(setOrder).catch((e) => setError(e.message))}>
          Cancel order
        </button>
      )}
      {error && <p className="error">{error}</p>}
    </section>
  );
}
