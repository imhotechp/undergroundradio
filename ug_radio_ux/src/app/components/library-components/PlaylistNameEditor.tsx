"use client";

import { useState } from "react";
import { renamePlaylist, revertPlaylistName } from "@/app/lib/api";

const MAX_NAME = 60;

/**
 * Rename a playlist, or put back the name mp3juug delivered.
 *
 * Collapsed to a single "Rename" link until used, because the name is the
 * thing someone came to this page to read, not to edit. Revert only appears
 * when there is a delivered name AND it differs from what's showing — on a
 * playlist that still has its original name, the option would do nothing.
 */
export function PlaylistNameEditor({
  id,
  name,
  originalName,
  onRenamed,
}: {
  id: string | number;
  name: string;
  originalName?: string;
  onRenamed: (next: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const [draft, setDraft] = useState(name);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const canRevert = Boolean(originalName) && originalName !== name;

  function start() {
    setDraft(name);
    setError("");
    setOpen(true);
  }

  async function save() {
    const next = draft.trim().replace(/\s+/g, " ");
    if (!next) {
      setError("Give the playlist a name.");
      return;
    }
    if (next === name) {
      setOpen(false);
      return;
    }
    setBusy(true);
    setError("");
    try {
      const res = await renamePlaylist(id, next);
      onRenamed(res.name);
      setOpen(false);
    } catch (err) {
      const e = err as { message?: string; fields?: Record<string, string> };
      setError(e?.fields?.name ?? e?.message ?? "Could not rename this playlist.");
    } finally {
      setBusy(false);
    }
  }

  async function revert() {
    setBusy(true);
    setError("");
    try {
      const res = await revertPlaylistName(id);
      onRenamed(res.name);
      setOpen(false);
    } catch (err) {
      const e = err as { message?: string };
      setError(e?.message ?? "Could not restore the original name.");
    } finally {
      setBusy(false);
    }
  }

  if (!open) {
    return (
      <div className="mt-1 flex items-center gap-3">
        <button
          type="button"
          onClick={start}
          className="text-xs text-white/40 underline underline-offset-2 active:opacity-60"
        >
          Rename
        </button>
        {canRevert && (
          <button
            type="button"
            onClick={revert}
            disabled={busy}
            className="truncate text-xs text-white/40 underline underline-offset-2 active:opacity-60 disabled:opacity-40"
          >
            {busy ? "Restoring..." : `Use "${originalName}"`}
          </button>
        )}
        {error && (
          <p role="alert" className="text-xs text-red-400">
            {error}
          </p>
        )}
      </div>
    );
  }

  return (
    <div className="mt-2">
      <div className="flex items-center gap-2">
        <input
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter") save();
            if (e.key === "Escape") setOpen(false);
          }}
          maxLength={MAX_NAME}
          autoFocus
          aria-label="Playlist name"
          className="min-w-0 flex-1 rounded-lg bg-white/10 px-3 py-2 text-sm text-[var(--theme-fg)] outline-none"
        />
        <button
          type="button"
          onClick={save}
          disabled={busy}
          className="rounded-lg bg-white/15 px-3 py-2 text-sm text-[var(--theme-fg)] active:opacity-70 disabled:opacity-40"
        >
          {busy ? "Saving..." : "Save"}
        </button>
        <button
          type="button"
          onClick={() => setOpen(false)}
          className="px-2 py-2 text-sm text-white/40 active:opacity-60"
        >
          Cancel
        </button>
      </div>
      {error && (
        <p role="alert" className="mt-1 text-xs text-red-400">
          {error}
        </p>
      )}
    </div>
  );
}
