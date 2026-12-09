"use client";
import type { ReactNode } from "react";

import { useMemo } from "react";
import Link from "next/link";
import type { Track } from "@/app/lib/api";
import { usePlayer, sameTrack } from "@/app/lib/player-context";
import { TrackRow } from "@/app/components/library-components/TrackRow";
import { FloatingPanel } from "@/app/components/library-components/FloatingPanel";
import { ChevronLeftIcon, ShuffleIcon } from "@/app/components/library-components/icons";
import { formatTotalDuration } from "@/app/components/library-components/format";

export function LibraryScreen({
  tracks,
  title = "Your Library",
  backHref,
  headerAction,
}: {
  tracks: Track[];
  title?: string;
  backHref?: string;
  // Rendered under the title. Used by a playlist page for its rename
  // control, which belongs with the name rather than in the track list.
  headerAction?: ReactNode;
}) {
  const { currentTrack, isPaused, playQueue, togglePlay, shuffle, toggleShuffle } = usePlayer();

  const totalDuration = useMemo(() => formatTotalDuration(tracks), [tracks]);

  function handleSelect(index: number) {
    if (sameTrack(tracks[index], currentTrack)) {
      togglePlay();
    } else {
      playQueue(tracks, index);
    }
  }

  // Toggles the mode (player-context's playNext then picks randomly, or
  // not, from here on) rather than reordering anything itself — queue stays
  // in natural order always, which is also what lets turning shuffle back
  // off resume sequentially from wherever the current track actually sits.
  // If nothing's playing yet, also kicks off a random track so tapping
  // Shuffle on an idle library actually starts something.
  function handleShuffleToggle() {
    toggleShuffle();
    if (!currentTrack && tracks.length > 0) {
      playQueue(tracks, Math.floor(Math.random() * tracks.length));
    }
  }

  return (
    <FloatingPanel>
      <header className="shrink-0 border-b border-white/5 bg-[rgb(var(--theme-bg-rgb)/25%)] px-4 pb-3 pt-5 backdrop-blur-md">
        <div className="flex items-center gap-1">
          {backHref && (
            <Link
              href={backHref}
              aria-label="Back"
              className="-ml-2 flex h-9 w-9 shrink-0 items-center justify-center text-white/70"
            >
              <ChevronLeftIcon />
            </Link>
          )}
          <h1 className="truncate text-3xl font-bold tracking-tight text-[var(--theme-fg)]">{title}</h1>
          {headerAction}
        </div>
        <div className="mt-1 flex items-center justify-between">
          <p className="text-sm text-white/40">
            {tracks.length} {tracks.length === 1 ? "Song" : "Songs"}
            {tracks.length > 0 && ` · ${totalDuration}`}
          </p>
          {tracks.length > 0 && (
            <button
              type="button"
              onClick={handleShuffleToggle}
              aria-pressed={shuffle}
              className={`flex items-center gap-1.5 rounded-full px-3 py-1.5 text-sm font-medium ${
                shuffle ? "text-white" : "bg-white/10 text-white/80 active:bg-white/20"
              }`}
              style={shuffle ? { backgroundColor: "var(--theme-accent)" } : undefined}
            >
              <ShuffleIcon />
              Shuffle
            </button>
          )}
        </div>
      </header>

      <div className="flex-1 overflow-y-auto text-[var(--theme-fg)]">
        {tracks.length === 0 ? (
          <p className="px-4 pt-6 text-white/50">No songs here yet.</p>
        ) : (
          <ul className="px-4">
            {tracks.map((track, index) => (
              <TrackRow
                key={`${track.song}-${track.artist_name}-${index}`}
                track={track}
                index={index}
                isPlaying={sameTrack(track, currentTrack) && !isPaused}
                onSelect={() => handleSelect(index)}
              />
            ))}
          </ul>
        )}
      </div>
    </FloatingPanel>
  );
}
