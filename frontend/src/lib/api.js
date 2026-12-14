export async function api(path, options = {}) {
  const statusRead = /^jobs\/[0-9a-f-]{36}$/i.test(path) && (!options.method || options.method === "GET");
  const url = statusRead ? "/job-status/" + path.slice(5) : "/api/" + path;
  const response = await fetch(url, {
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
