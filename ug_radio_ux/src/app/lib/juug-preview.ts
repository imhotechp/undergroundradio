// What's on a download card, read from mp3juug before anyone signs up.
//
// Why this exists: redeeming a card used to be the only way to find out what
// was on it, which puts the two steps in the worst possible order. A fan
// signed up to discover what they'd got, and a fan holding an already-spent
// card signed up only to be told it was dead — we'd taken their details and
// given them nothing.
//
// Two properties of mp3juug's endpoint this file leans on:
//   * it is read-only. Previewing a card never claims or burns it, so this is
//     safe on mount, on a retry, and twice over under React Strict Mode.
//   * it never returns the full-length url. The audio is what the card buys.
//     What it does return is `clipUrl`: a separate ~10s object, cut from the
//     song at upload time, under a random key that has nothing of the song's
//     own key in it. That one is safe to play — the limit is the file itself,
//     not a promise the player is asked to keep — so never reach for a
//     full-length url here, and never treat a missing clip as an error.

import { formatSeconds } from "@/app/components/library-components/format";

const MP3JUUG_BASE_URL =
  process.env.NEXT_PUBLIC_MP3JUUG_BASE_URL ?? "https://mp3juug.com";

// The preview is a nicety. The redemption is the point. If mp3juug is slow or
// down we drop the preview and show the form, rather than leave someone
// holding a physical card staring at a spinner.
const PREVIEW_TIMEOUT_MS = 3000;

export type JuugPreviewStatus = "available" | "processing" | "used";

export interface JuugPreviewTrack {
  title: string;
  duration: number | null; // seconds; null when the artist's upload never recorded one
  coverArt: string;
  // Public url of a ~10s preview clip, or '' when there isn't one: anything
  // uploaded before clips existed, or whose encode didn't happen. Renders as
  // a track with no play button, never a broken one.
  clipUrl: string;
}

export interface JuugPreview {
  status: JuugPreviewStatus;
  // Set only when status is "used". Deliberately no indication of *who*
  // redeemed it — a found card must not expose whose account it went to.
  usedAt: string | null;
  artistName: string;
  coverArt: string;
  trackCount: number;
  tracks: JuugPreviewTrack[];
}

const STATUSES: JuugPreviewStatus[] = ["available", "processing", "used"];

function str(value: unknown): string {
  return typeof value === "string" ? value : "";
}

// Cross-origin JSON, so nothing here is trusted to be the right shape — a
// malformed field degrades that one row instead of throwing out the preview.
function normalizeTrack(raw: unknown): JuugPreviewTrack {
  const t = (raw ?? {}) as Record<string, unknown>;
  const duration = typeof t.duration === "number" && Number.isFinite(t.duration) && t.duration > 0
    ? t.duration
    : null;
  return {
    title: str(t.title),
    duration,
    coverArt: str(t.coverArt),
    clipUrl: str(t.clipUrl),
  };
}

function normalize(raw: unknown): JuugPreview | null {
  if (!raw || typeof raw !== "object") return null;
  const d = raw as Record<string, unknown>;
  const status = STATUSES.includes(d.status as JuugPreviewStatus)
    ? (d.status as JuugPreviewStatus)
    : null;
  if (!status) return null; // an unrecognized status is not something to guess at
  const tracks = Array.isArray(d.tracks) ? d.tracks.map(normalizeTrack) : [];
  return {
    status,
    usedAt: typeof d.usedAt === "string" ? d.usedAt : null,
    artistName: str(d.artistName),
    coverArt: str(d.coverArt),
    trackCount: typeof d.trackCount === "number" ? d.trackCount : tracks.length,
    tracks,
  };
}

/**
 * Returns what's on `token`'s card, or null if we couldn't find out.
 *
 * Never throws and never rejects: every failure is null, and null means "show
 * the form without a preview", never "this card is bad". That includes a 404.
 * mp3juug only 404s a token it holds no record of, but treating that as proof
 * of a dead card would mean one misconfiguration on our side could dead-end
 * cards that are perfectly good. The redeem attempt stays the source of truth
 * on whether a card works; this only ever adds information.
 */
export async function fetchJuugPreview(token: string): Promise<JuugPreview | null> {
  if (!token) return null;
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), PREVIEW_TIMEOUT_MS);
  try {
    const res = await fetch(
      `${MP3JUUG_BASE_URL}/musicv2/preview?token=${encodeURIComponent(token)}`,
      {
        // The endpoint answers Access-Control-Allow-Origin: *, which the
        // browser refuses to pair with credentials. Nothing here is
        // per-account anyway — the token is the whole of the request.
        credentials: "omit",
        signal: controller.signal,
        headers: { Accept: "application/json" },
      },
    );
    if (!res.ok) return null;
    return normalize(await res.json());
  } catch {
    return null; // offline, CORS, timeout, bad JSON — all the same answer here
  } finally {
    clearTimeout(timer);
  }
}

// formatSeconds is the player's own seconds -> "M:SS", reused so a track
// reads the same length here as it does once it's in the library. These two
// wrappers only add "we don't know" — it returns "0:00" for a missing length,
// which would show a card full of silent tracks.

/** Seconds to "3:05". Null when there's no length worth showing. */
export function formatTrackLength(seconds: number | null): string | null {
  if (seconds == null || !Number.isFinite(seconds) || seconds <= 0) return null;
  return formatSeconds(seconds);
}

/** Combined running time, or null if no track reported one. */
export function totalTrackLength(tracks: JuugPreviewTrack[]): string | null {
  const total = tracks.reduce((sum, t) => sum + (t.duration ?? 0), 0);
  return total > 0 ? formatSeconds(total) : null;
}

/** "March 3, 2026" from the ISO date on a spent card; null if unparseable. */
export function formatUsedAt(usedAt: string | null): string | null {
  if (!usedAt) return null;
  const date = new Date(usedAt);
  if (Number.isNaN(date.getTime())) return null;
  return date.toLocaleDateString(undefined, {
    year: "numeric",
    month: "long",
    day: "numeric",
  });
}
