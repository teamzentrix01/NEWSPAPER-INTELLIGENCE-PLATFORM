export async function api(path, options = {}) {
  const statusRead = /^jobs\/[0-9a-f-]{36}$/i.test(path) && (!options.method || options.method === "GET");
  const url = statusRead ? "/job-status/" + path.slice(5) : "/api/" + path;
  const readOnly = !options.method || options.method.toUpperCase() === "GET";
  let response;
  let lastError;
  for (let attempt = 0; attempt < (readOnly ? 3 : 1); attempt += 1) {
    try {
      response = await fetch(url, { credentials: "same-origin", cache: "no-store", ...options });
      if (response.status !== 502 && response.status !== 503 && response.status !== 504) break;
    } catch (error) {
      lastError = error;
    }
    if (attempt < 2) await new Promise((resolve) => setTimeout(resolve, 350 * (attempt + 1)));
  }
  if (!response) throw lastError || new Error("Cannot reach the newspaper backend.");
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
