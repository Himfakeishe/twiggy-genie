// All talking to the server happens here.
let token = localStorage.getItem("token");

export const getToken = () => token;

export function setToken(value) {
  token = value;
  if (value) localStorage.setItem("token", value);
  else localStorage.removeItem("token");
}

async function send(path, { method = "GET", body, signal } = {}) {
  const response = await fetch(path, {
    method,
    signal,
    headers: {
      ...(body && { "Content-Type": "application/json" }),
      ...(token && { Authorization: `Bearer ${token}` }),
    },
    body: body && JSON.stringify(body),
  });
  if (!response.ok) {
    const problem = await response.json().catch(() => ({}));
    const detail = Array.isArray(problem.detail) ? `Please check: ${problem.detail[0].loc.at(-1)}` : null;
    const error = new Error(problem.message || detail || "The server did not answer. Please try again.");
    error.status = response.status;
    throw error;
  }
  return response;
}

export async function api(path, options) {
  const response = await send(path, options);
  return response.status === 204 ? null : response.json();
}

// Reads a server-sent event stream and calls onEvent for each message.
export async function stream(path, options, onEvent) {
  const reader = (await send(path, options)).body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) return;
    buffer += value;
    const messages = buffer.split("\n\n");
    buffer = messages.pop();
    for (const message of messages) if (message.startsWith("data: ")) onEvent(JSON.parse(message.slice(6)));
  }
}
