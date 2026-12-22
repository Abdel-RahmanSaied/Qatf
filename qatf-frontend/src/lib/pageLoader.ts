import type { ComponentType } from "react";

/** Register at startup. A tab may outlive the hashed files of its build.
 * React Router has already put the destination in the address bar, so
 * reloading fetches the current app without repeating the upload. */
export function pageLoader(load: () => Promise<{ default: ComponentType }>, fallback: ComponentType) {
  const entry = window.location.pathname;
  return async () => {
    const destination = window.location.pathname;
    try {
      return await load();
    } catch {
      // A reload starts at destination. A second failure shows a manual retry.
      if (entry !== destination && window.location.pathname === destination) {
        window.location.reload();
      }
      return { default: fallback };
    }
  };
}
