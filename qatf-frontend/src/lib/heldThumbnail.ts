// A thumbnail chosen on New job whose upload failed. The job goes on without it,
// so the picture is kept for the job's page to offer again. In memory only: a
// `File` does not survive a reload, and the page then asks for it once more.
const held = new Map<string, File>();

export function holdThumbnail(jobId: string, file: File): void {
  held.set(jobId, file);
}

export function heldThumbnail(jobId: string): File | null {
  return held.get(jobId) ?? null;
}

export function dropThumbnail(jobId: string): void {
  held.delete(jobId);
}

/** What New job hands to the job's page through the router. */
export interface ThumbnailFailed {
  thumbnailFailed: string;
}

export function thumbnailFailure(state: unknown): string | null {
  const reason = (state as Partial<ThumbnailFailed> | null)?.thumbnailFailed;
  return typeof reason === "string" ? reason : null;
}
