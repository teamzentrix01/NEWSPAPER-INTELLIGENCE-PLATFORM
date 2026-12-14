const backend = (process.env.BACKEND_URL || "http://127.0.0.1:8000").replace(/\/$/, "");

export async function GET(request, { params }) {
  const { jid } = await params;
  if (!/^[a-f0-9-]{36}$/i.test(jid)) {
    return Response.json({ detail: "Invalid job ID" }, { status: 400 });
  }
  const headers = new Headers();
  for (const name of ["authorization", "cookie"]) {
    const value = request.headers.get(name);
    if (value) headers.set(name, value);
  }
  // Only retry the idempotent progress read. Never replay an upload or a job.
  for (let attempt = 0; attempt < 2; attempt++) {
    if (request.signal.aborted) break;
    try {
      const upstream = await fetch(backend + "/api/jobs/" + jid, {
        cache: "no-store", headers, redirect: "error",
        signal: AbortSignal.any([request.signal, AbortSignal.timeout(8000)]),
      });
      const body = await upstream.text();
      if (upstream.status < 500 || attempt) {
        return new Response(body, {
          status: upstream.status,
          headers: { "content-type": "application/json", "cache-control": "private, no-store" },
        });
      }
    } catch {
      if (request.signal.aborted) break;
    }
    if (!attempt) await new Promise(resolve => setTimeout(resolve, 450));
  }
  return Response.json({ detail: "Progress temporarily unavailable" },
    { status: 503, headers: { "cache-control": "no-store" } });
}
