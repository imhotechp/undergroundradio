import { clearTokens, getAccessToken, getRefreshToken, setAccessToken, setTokens } from "@/app/lib/auth";
import type { ThemeColors } from "@/app/lib/theme-preferences";

const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://127.0.0.1:8000";

export interface Track {
  song: string;
  artist_name: string;
  coverArt?: string;
  url?: string;
  producer?: string;
  lyrics?: string;
  duration?: string | null;
  plays?: number | null;
  nft_status?: boolean | null;
  media_type?: "audio" | "video";
  // Adaptive HLS master playlist — set once a video's background transcode
  // finishes. Blank until then; the raw `url` is directly playable (single
  // quality) in the meantime.
  hls_url?: string;
}

export interface Playlist {
  id: number;
  name: string;
  // The juug's name as mp3juug delivered it. Blank on playlists made before
  // mp3juug started sending it, and on any delivery that carried none — in
  // which case there is nothing to revert to and the UI doesn't offer it.
  original_name?: string;
  coverArt?: string;
  song_count: number;
}

export interface PlaylistDetail {
  id: number;
  name: string;
  original_name?: string;
  songs: Track[];
}

export interface Profile {
  username: string;
  email: string;
  phone_number: string | null;
  theme?: Partial<ThemeColors>;
  // False for an account created by redeeming a card without choosing a
  // password. Decides whether the account page offers "Set a password" or
  // "Change password", and whether it asks for the current one.
  has_password?: boolean;
}

export class ApiError extends Error {
  status: number;
  // Present when the backend attached the failure to specific input(s)
  // (e.g. { username: "That username is already taken." }) so a form can
  // show each error under its own field instead of one generic message.
  fields?: Record<string, string>;
  constructor(status: number, message: string, fields?: Record<string, string>) {
    super(message);
    this.status = status;
    this.fields = fields;
  }
}

// Access tokens live 5 minutes; refresh tokens live 1 day. This dedupes
// concurrent 401s into a single refresh call instead of firing one per
// in-flight request.
let refreshPromise: Promise<string> | null = null;

function refreshAccessToken(): Promise<string> {
  if (!refreshPromise) {
    refreshPromise = (async () => {
      const refresh = getRefreshToken();
      if (!refresh) throw new Error("No refresh token");
      const response = await fetch(`${API_BASE_URL}/token/refresh/`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ refresh }),
      });
      if (!response.ok) throw new Error("Refresh failed");
      const body = await response.json();
      setAccessToken(body.access);
      return body.access as string;
    })().finally(() => {
      refreshPromise = null;
    });
  }
  return refreshPromise;
}

async function apiFetch(path: string, options: RequestInit = {}) {
  const doFetch = (accessToken: string | null) => {
    const headers = new Headers(options.headers);
    headers.set("Content-Type", "application/json");
    if (accessToken) headers.set("Authorization", `Bearer ${accessToken}`);
    return fetch(`${API_BASE_URL}${path}`, { ...options, headers });
  };

  let response = await doFetch(getAccessToken());

  if (response.status === 401) {
    try {
      const newAccessToken = await refreshAccessToken();
      response = await doFetch(newAccessToken);
    } catch {
      clearTokens();
      throw new ApiError(401, "Session expired. Please log in again.");
    }
  }

  if (response.status === 401) {
    clearTokens();
    throw new ApiError(401, "Session expired. Please log in again.");
  }
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    throw new ApiError(response.status, body?.error ?? "Something went wrong.");
  }
  return response.json();
}

// `identifier` is a username or the email the account was created with —
// LoginView resolves an address to its username before authenticating.
export async function login(identifier: string, password: string, token?: string) {
  const query = token ? `?token=${encodeURIComponent(token)}` : "";
  const response = await fetch(`${API_BASE_URL}/login/${query}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ username: identifier, password }),
  });
  const body = await response.json().catch(() => null);
  if (!response.ok) {
    throw new ApiError(response.status, body?.error ?? "Login failed.");
  }
  setTokens(body.access, body.refresh);
  return body;
}

// Email is the only thing required. A password is optional: without one the
// account is created with an unusable password and gets in via the emailed
// link from requestPasswordReset, which sets the first one. The backend
// derives a username from the address, so none is sent.
export async function signup(email: string, password?: string, token?: string) {
  const query = token ? `?token=${encodeURIComponent(token)}` : "";
  const response = await fetch(`${API_BASE_URL}/musicv2/${query}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    // Omitted rather than sent blank — the serializer treats a missing
    // password and an empty one the same, but sending nothing says what is
    // meant.
    body: JSON.stringify(password ? { email, password } : { email }),
  });
  const body = await response.json().catch(() => null);
  if (!response.ok) {
    const fields = body?.errors as Record<string, string> | undefined;
    const message = fields ? Object.values(fields)[0] : (body?.error ?? "Signup failed.");
    throw new ApiError(response.status, message, fields);
  }
  setTokens(body.access, body.refresh);
  return body;
}

// Also the way into an account that never had a password: the emailed link
// sets the first one. Takes a username or an email.
export async function requestPasswordReset(identifier: string): Promise<{ detail: string }> {
  const response = await fetch(`${API_BASE_URL}/password-reset/`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ username: identifier }),
  });
  const body = await response.json().catch(() => null);
  if (!response.ok) {
    throw new ApiError(response.status, body?.error ?? "Something went wrong.");
  }
  return body;
}

export async function confirmPasswordReset(
  uid: string,
  token: string,
  newPassword: string,
): Promise<{ detail: string }> {
  const response = await fetch(`${API_BASE_URL}/password-reset/confirm/`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ uid, token, new_password: newPassword }),
  });
  const body = await response.json().catch(() => null);
  if (!response.ok) {
    throw new ApiError(response.status, body?.error ?? "Could not reset password.");
  }
  return body;
}

export async function getLibrary(): Promise<Track[]> {
  return apiFetch("/ground/");
}

export async function getPlaylists(): Promise<Playlist[]> {
  return apiFetch("/playlists/");
}

export async function getPlaylist(id: string): Promise<PlaylistDetail> {
  return apiFetch(`/playlists/${id}/`);
}

export interface PlaylistNameResult {
  id: number;
  name: string;
  original_name: string;
  reverted: boolean;
}

export async function renamePlaylist(id: string | number, name: string): Promise<PlaylistNameResult> {
  return apiFetch(`/playlists/${id}/`, { method: "PATCH", body: JSON.stringify({ name }) });
}

/** Puts back the name mp3juug delivered. 400s if the playlist never had one. */
export async function revertPlaylistName(id: string | number): Promise<PlaylistNameResult> {
  return apiFetch(`/playlists/${id}/`, { method: "PATCH", body: JSON.stringify({ revert: true }) });
}

export async function getMe(): Promise<Profile> {
  return apiFetch("/me/");
}

export async function updateTheme(theme: Partial<ThemeColors>): Promise<{ theme: ThemeColors }> {
  return apiFetch("/me/", { method: "PATCH", body: JSON.stringify({ theme }) });
}

export async function updateUsername(username: string): Promise<{ username: string }> {
  return apiFetch("/me/", { method: "PATCH", body: JSON.stringify({ username }) });
}

// Deletes the signed-in account outright — its libraries go with it, the
// songs in them do not (those are the artists' uploads, shared with every
// other listener who redeemed them). There is nothing to undo it with, so the
// username has to be typed back: the backend compares it and refuses a
// mismatch, which is the check, not just the UI asking twice.
//
// The caller is responsible for clearing the stored tokens afterwards. The
// access token is already dead by then — it names a user row that no longer
// exists — but it stays in localStorage until something removes it, and a
// page that reads it would sit in a 401 loop.
export async function deleteAccount(confirm: string): Promise<{
  deleted: boolean;
  playlists_deleted: number;
}> {
  return apiFetch("/me/", { method: "DELETE", body: JSON.stringify({ confirm }) });
}

// Sets or changes the signed-in account's password. `currentPassword` is
// required only when there already is one — an account that signed up with
// just an email has nothing to prove, and asking for it would be the dead end
// this exists to remove. The account comes from the session, never the body.
export async function setPassword(
  newPassword: string,
  currentPassword?: string,
): Promise<{ detail: string; had_password: boolean }> {
  return apiFetch("/set-password/", {
    method: "POST",
    body: JSON.stringify(
      currentPassword
        ? { new_password: newPassword, current_password: currentPassword }
        : { new_password: newPassword },
    ),
  });
}

// Redeems a /musicv2?token=... link using the caller's existing session,
// for when they're already logged in and shouldn't have to re-enter
// credentials just to pick up the song that link references.
export async function redeemToken(token: string): Promise<{ detail: string }> {
  return apiFetch(`/musicv2/redeem/?token=${encodeURIComponent(token)}`, { method: "POST" });
}
