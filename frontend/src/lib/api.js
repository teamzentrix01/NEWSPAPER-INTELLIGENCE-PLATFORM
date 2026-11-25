export async function api(path, options = {}) {
  const response = await fetch("/api/" + path, {
    credentials: "same-origin", cache: "no-store", ...options
  });
  if (response.ok) return response.json();
  if (response.status === 401 && path !== "session" && path !== "auth/login") {
    window.dispatchEvent(new Event("session-expired"));
  }
  const payload = await response.json().catch(() => ({}));
  const error = new Error(typeof payload.detail === "string" ? payload.detail :
    response.status >= 500 ? "Cannot reach the newspaper backend." : "Request failed.");
  error.status = response.status;
  throw error;
}
