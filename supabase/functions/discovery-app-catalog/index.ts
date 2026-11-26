// Read-only transport. The operator signs the supplied envelope outside Supabase.
const envelope = Deno.env.get("DISCOVERY_CATALOG_ENVELOPE") ?? "";
const bytes = new TextEncoder().encode(envelope);
let etag = "";
if (bytes.length > 0 && bytes.length <= 128 * 1024) {
  const sha = new Uint8Array(await crypto.subtle.digest("SHA-256", bytes));
  etag = '"' + Array.from(sha, (part) => part.toString(16).padStart(2, "0")).join("") + '"';
}

Deno.serve((request: Request): Response => {
  if (request.method !== "GET" && request.method !== "HEAD") {
    return new Response(null, {status: 405, headers: {"Allow": "GET, HEAD"}});
  }
  if (!etag) return new Response(null, {status: 503, headers: {"Cache-Control": "no-store"}});
  const headers = {
    "Cache-Control": "public, max-age=900",
    "Content-Type": "application/json",
    "X-Content-Type-Options": "nosniff",
    "ETag": etag,
  };
  if (request.headers.get("If-None-Match") === etag) {
    return new Response(null, {status: 304, headers});
  }
  return new Response(request.method === "HEAD" ? null : envelope, {headers});
});
