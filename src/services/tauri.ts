import type { DesktopRuntimeInfo } from '../types/api';

interface TauriInternals {
  invoke?: <T>(cmd: string, args?: Record<string, unknown>) => Promise<T>;
}

declare global {
  interface Window {
    __TAURI_INTERNALS__?: TauriInternals;
  }
}

/**
 * Returns true when the React frontend is running inside the Tauri 2 desktop window.
 */
export function isTauriRuntime(): boolean {
  return typeof window !== 'undefined' && typeof window.__TAURI_INTERNALS__?.invoke === 'function';
}

/**
 * Reads native desktop metadata from src-tauri/src/lib.rs when running in Tauri 2.
 * Returns null honestly when running in a standard web browser.
 */
export async function fetchDesktopRuntimeInfo(): Promise<DesktopRuntimeInfo | null> {
  if (!isTauriRuntime() || !window.__TAURI_INTERNALS__?.invoke) {
    return null;
  }
  return window.__TAURI_INTERNALS__.invoke<DesktopRuntimeInfo>('get_desktop_runtime_info');
}
