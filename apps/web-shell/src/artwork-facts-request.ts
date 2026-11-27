import type { ArtworkFacts } from "../../../packages/sdk/src/artwork-facts";
import { RequestError } from "./request-error";

export async function readArtworkFacts(
  request: <T>(
    path: string,
    body?: unknown,
    options?: { signal?: AbortSignal },
  ) => Promise<T>,
  scope: URLSearchParams,
  signal: AbortSignal,
) {
  try {
    return await request<ArtworkFacts>(
      `/api/app-artwork-facts?${scope}`,
      undefined,
      {
        signal,
      },
    );
  } catch (error) {
    if (error instanceof RequestError && error.code === "artwork-filtered")
      return { filtered: true as const };
    throw error;
  }
}
