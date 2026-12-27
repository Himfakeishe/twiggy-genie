import { useState } from "react";
import { api, setToken } from "./api.js";

const CITIES = ["Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"];
const DIETS = { veg: "Vegetarian", jain: "Jain", eggetarian: "Eggetarian", nonveg: "Non-vegetarian" };
const ALLERGENS = ["dairy", "egg", "gluten", "peanut", "shellfish", "soy", "tree_nut"];

export default function SignIn({ onDone }) {
  const [mode, setMode] = useState("demo");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(event) {
    event.preventDefault();
    const form = new FormData(event.target);
    const text = Object.fromEntries(form);
    const profile = {
      city: text.city, diet: text.diet, allergens: form.getAll("allergens"), budget: Number(text.budget) || null,
    };
    const [path, body] = {
      demo: ["/api/eval/token", profile],
      signup: ["/api/auth/signup", { ...profile, name: text.name, email: text.email, password: text.password, address: text.address }],
      login: ["/api/auth/login", { email: text.email, password: text.password }],
    }[mode];
    setBusy(true);
    setError("");
    try {
      setToken((await api(path, { method: "POST", body })).token);
      await onDone();
    } catch (problem) {
      setError(problem.message);
      setBusy(false);
    }
  }

  return (
    <main className="signin">
      <div className="pitch">
        <strong className="logo">Genie <span>by Twiggy</span></strong>
        <h1>Say what you feel like eating.</h1>
        <p>Genie finds it, checks it against your diet and allergies, and orders only after you say yes.</p>
      </div>
      <form onSubmit={submit}>
        <div className="tabs">
          {[["demo", "Try it"], ["signup", "Sign up"], ["login", "Log in"]].map(([key, label]) => (
            <button type="button" key={key} aria-pressed={mode === key} onClick={() => { setMode(key); setError(""); }}>
              {label}
            </button>
          ))}
        </div>
        {mode === "demo" && <p>No account needed. Pick a profile and start.</p>}
        {mode === "signup" && <label>Name<input name="name" autoComplete="name" /></label>}
        {mode !== "demo" && (
          <>
            <label>Email<input name="email" type="email" autoComplete="email" required /></label>
            <label>Password
              <input name="password" type="password" minLength={mode === "signup" ? 8 : 1} required
                autoComplete={mode === "signup" ? "new-password" : "current-password"} />
            </label>
          </>
        )}
        {mode === "signup" && <label>Delivery address<input name="address" minLength="3" required /></label>}
        {mode !== "login" && (
          <>
            <div className="row">
              <label>City<select name="city">{CITIES.map((c) => <option key={c}>{c}</option>)}</select></label>
              <label>Diet
                <select name="diet">
                  {Object.entries(DIETS).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
                </select>
              </label>
              <label>Usual budget ₹<input name="budget" type="number" min="1" placeholder="optional" /></label>
            </div>
            <fieldset>
              <legend>Allergies</legend>
              {ALLERGENS.map((a) => (
                <label key={a}><input type="checkbox" name="allergens" value={a} />{a.replace("_", " ")}</label>
              ))}
            </fieldset>
          </>
        )}
        {error && <p className="error" role="alert">{error}</p>}
        <button className="main" disabled={busy}>
          {{ demo: "Start ordering", signup: "Create account", login: "Log in" }[mode]}
        </button>
      </form>
    </main>
  );
}
