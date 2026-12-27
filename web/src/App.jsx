import { useCallback, useEffect, useState } from "react";
import { api, getToken, setToken } from "./api.js";
import Cart from "./Cart.jsx";
import Chat from "./Chat.jsx";
import SignIn from "./SignIn.jsx";

export default function App() {
  const [profile, setProfile] = useState(null);
  const [cart, setCart] = useState(null);
  const [loading, setLoading] = useState(Boolean(getToken()));

  const signOut = useCallback(() => {
    setToken(null);
    setProfile(null);
    setCart(null);
  }, []);

  const refreshCart = useCallback(() => api("/api/cart").then(setCart).catch(() => {}), []);

  const load = useCallback(async () => {
    try {
      setProfile(await api("/api/me"));
      await refreshCart();
    } catch (error) {
      if (error.status === 401) signOut();
    } finally {
      setLoading(false);
    }
  }, [refreshCart, signOut]);

  useEffect(() => {
    if (getToken()) load();
  }, [load]);

  if (loading) return <p className="loading">Loading…</p>;
  if (!profile) return <SignIn onDone={load} />;

  return (
    <div className="app">
      <header>
        <strong className="logo">Genie <span>by Twiggy</span></strong>
        <span className="facts">
          {[profile.city, profile.diet, ...profile.allergens.map((a) => `no ${a.replace("_", " ")}`)].join(" · ")}
        </span>
        <Connect />
        <button className="quiet" onClick={() => api("/api/auth/logout", { method: "POST" }).finally(signOut)}>
          Sign out
        </button>
      </header>
      <Chat onCartChange={refreshCart} />
      <Cart cart={cart} setCart={setCart} />
    </div>
  );
}

// Gives the user a token for Claude Desktop, Cursor or MCP Inspector.
function Connect() {
  const [token, setShown] = useState(null);
  const create = () => api("/api/tokens", { method: "POST" }).then((answer) => setShown(answer.token));
  return (
    <>
      <button className="quiet" onClick={create}>Use in Claude or Cursor</button>
      {token && (
        <div className="dialog" role="dialog" aria-label="Connect another assistant">
          <div>
            <h2>Connect another assistant</h2>
            <p>MCP address</p>
            <code>{location.origin}/mcp</code>
            <p>Header. Treat it like a password; it is shown only once.</p>
            <code>Authorization: Bearer {token}</code>
            <button onClick={() => setShown(null)}>Done</button>
          </div>
        </div>
      )}
    </>
  );
}
