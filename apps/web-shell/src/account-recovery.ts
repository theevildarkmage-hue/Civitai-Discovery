import { readingScope } from "./reading-session";
import { RequestError } from "./request-error";
import {
  AccountActionPause,
  type AccountAvailability,
} from "../../../packages/sdk/src/action-recovery";

type Request = <T>(path: string, body?: unknown) => Promise<T>;
const pending = new Map<string, Promise<AccountAvailability>>();

function readiness(
  scope: string,
  request: Request,
): Promise<AccountAvailability> {
  if (readingScope() !== scope) return Promise.resolve("retired");
  const existing = pending.get(scope);
  if (existing) return existing;
  const current = request<{
    authenticated: boolean;
    readingScope?: string;
    blocked?: string;
  }>("/api/bootstrap")
    .then((state): AccountAvailability => {
      if (readingScope() !== scope) return "retired";
      if (state.authenticated)
        return state.readingScope === scope ? "ready" : "retired";
      return state.blocked === "civitai-unavailable" ? "waiting" : "retired";
    })
    .finally(() => pending.delete(scope));
  pending.set(scope, current);
  return current;
}

export async function scopedAccountAction<T>(
  path: string,
  request: Request,
  command?: unknown,
  scope = readingScope(),
  extra?: URLSearchParams,
): Promise<T> {
  if (scope && readingScope() !== scope)
    throw new Error("The active account changed.");
  const scoped = scope ? path + "&reading_scope=" + scope : path;
  const endpoint = extra ? scoped + "&" + extra.toString() : scoped;
  try {
    return await request<T>(endpoint, command);
  } catch (error) {
    if (
      scope &&
      error instanceof RequestError &&
      error.httpStatus === 401 &&
      error.code === "civitai-unavailable"
    )
      throw new AccountActionPause(
        error.message,
        () => readiness(scope, request),
        () => readingScope() === scope,
      );
    throw error;
  }
}
