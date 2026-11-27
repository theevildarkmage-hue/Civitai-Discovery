export type AccountAvailability = "ready" | "waiting" | "retired";

/** Provided by the app's transport adapter only for a known temporary session denial. */
export class AccountActionPause extends Error {
  constructor(
    message: string,
    readonly readiness: () => Promise<AccountAvailability>,
    readonly activeAccount: () => boolean,
  ) {
    super(message);
  }
}

export const accountRetryMessage =
  "Civitai verification is temporarily unavailable. Retrying account access automatically.";
const retryDelays = [1, 2, 4, 8, 15, 30, 60];

/** Recover only a read for the active surface. No mutation callback is accepted. */
export async function retryAccountRead<T>(
  error: unknown,
  stillCurrent: () => boolean,
  read: () => Promise<T>,
  announce: (message: string) => void,
): Promise<T | undefined> {
  if (!(error instanceof AccountActionPause)) throw error;
  const active = () => stillCurrent() && error.activeAccount();
  announce(accountRetryMessage);
  for (const delay of retryDelays) {
    await new Promise<void>((resolve) =>
      window.setTimeout(resolve, delay * 1000),
    );
    if (!active()) return;
    if (document.visibilityState === "hidden") continue;
    const readiness = await error.readiness().catch(() => "waiting" as const);
    if (!active()) return;
    if (readiness === "retired")
      throw new Error(
        "Your session changed or expired. Sign in again to use account actions.",
      );
    if (readiness !== "ready") continue;
    try {
      const state = await read();
      return active() ? state : undefined;
    } catch (readError) {
      if (!active()) return;
      if (!(readError instanceof AccountActionPause)) throw readError;
    }
  }
  throw new Error(
    "Civitai verification is still unavailable. Check again when the connection returns.",
  );
}
