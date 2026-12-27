import { useState } from "react";
import { api } from "./api.js";

export default function Cart({ cart, setCart }) {
  const [error, setError] = useState("");

  async function change(item, quantity) {
    setError("");
    try {
      setCart(await api(`/api/cart/items/${item.dish_id}`, { method: "PUT", body: { quantity } }));
    } catch (problem) {
      setError(problem.status === 409 && cart.max_total ? `That goes over your limit of ₹${cart.max_total}. Tell Genie if you want to raise it.` : problem.message);
    }
  }

  return (
    <aside className="cart" aria-label="Cart">
      <h2>Your cart</h2>
      {!cart?.items.length ? <p className="hint">Empty. Dishes appear here as Genie adds them.</p> : (
        <>
          <p>{cart.restaurant_name}</p>
          <ul>
            {cart.items.map((item) => (
              <li key={item.dish_id}>
                <span>{item.name}</span>
                <span className="price">₹{item.line_total}</span>
                <span className="quantity">
                  <button aria-label={`One less ${item.name}`} onClick={() => change(item, item.quantity - 1)}>−</button>
                  {item.quantity}
                  <button aria-label={`One more ${item.name}`} onClick={() => change(item, item.quantity + 1)}>+</button>
                </span>
              </li>
            ))}
          </ul>
          <p className="total"><span>Total</span><span>₹{cart.total}</span></p>
          <p className="hint">Arrives in about {cart.eta_minutes} min{cart.max_total ? `. Your limit: ₹${cart.max_total}` : ""}</p>
        </>
      )}
      {error && <p className="error" role="alert">{error}</p>}
    </aside>
  );
}
