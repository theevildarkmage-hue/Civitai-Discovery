const statusElement = document.querySelector("#service-status");

async function checkStatus(element: Element): Promise<void> {
  try {
    const response = await fetch("/healthz", {
      cache: "no-store",
      signal: AbortSignal.timeout(3_000),
    });
    const body: unknown = await response.json();
    if (
      !response.ok ||
      !body ||
      typeof body !== "object" ||
      !("status" in body) ||
      body.status !== "ok"
    ) {
      throw new Error("Health check did not succeed");
    }
    element.textContent = "Local server is running";
    element.setAttribute("data-state", "ready");
  } catch {
    element.textContent = "Local server is unavailable. Reload to try again.";
    element.setAttribute("data-state", "unavailable");
  }
}

if (statusElement) void checkStatus(statusElement);
