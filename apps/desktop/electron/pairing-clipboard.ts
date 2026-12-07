export interface ClipboardTextPort {
  readText(): string | Promise<string>;
  clear(): void;
}

/** Clear only the exact one-time code; never erase a later unrelated clipboard value. */
export async function clearIfMatching(clipboard: ClipboardTextPort, expected: string): Promise<boolean> {
  try {
    if (await clipboard.readText() !== expected) return false;
    clipboard.clear();
    return true;
  } catch {
    return false;
  }
}

/** Schedule conditional clearing against the server's absolute expiry. */
export function schedulePairingClipboardClear(
  clipboard: ClipboardTextPort,
  code: string,
  expiresAtMs: number,
  now = Date.now(),
  onExpiry?: () => void,
): NodeJS.Timeout | undefined {
  if (!Number.isFinite(expiresAtMs) || expiresAtMs <= now) return undefined;
  const timer = setTimeout(() => { void clearIfMatching(clipboard, code).finally(() => onExpiry?.()); }, expiresAtMs - now);
  timer.unref();
  return timer;
}
