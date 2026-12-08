"use client";

import { useEffect, useRef, useState } from "react";
import { TrackArt, gradientForIndex } from "@/app/components/library-components/track-art";
import {
  formatTrackLength,
  totalTrackLength,
  type JuugPreview,
  type JuugPreviewTrack,
} from "@/app/lib/juug-preview";

// A long juug would push the signup form off the bottom of a phone screen, and
// the point of the preview is that both are visible at once. Six is enough to
// prove there's a real record here; the count carries the rest.
const MAX_LISTED = 6;

const CARD =
  "rounded-2xl border border-white/10 bg-[rgb(var(--theme-bg-rgb)/70%)] p-6 shadow-2xl backdrop-blur-xl";

function Hero({ src }: { src: string }) {
  if (src) {
    return (
      // eslint-disable-next-line @next/next/no-img-element -- external R2 URL, not in next/image's allowed domains
      <img
        src={src}
        alt=""
        className="aspect-square w-full rounded-xl object-cover shadow-lg"
      />
    );
  }
  return (
    <div
      className="aspect-square w-full rounded-xl shadow-lg"
      style={{ backgroundImage: gradientForIndex(0) }}
    />
  );
}

function PlayIcon({ playing }: { playing: boolean }) {
  return (
    <svg width="14" height="14" viewBox="0 0 24 24" fill="currentColor" aria-hidden>
      {playing ? (
        <path d="M6 5h4v14H6zM14 5h4v14h-4z" />
      ) : (
        <path d="M8 5v14l11-7z" />
      )}
    </svg>
  );
}

/**
 * One track row. Plays its clip when there is one, and is a plain row when
 * there isn't — a dead play button would be worse than none.
 */
function TrackRow({
  track,
  index,
  playing,
  onToggle,
}: {
  track: JuugPreviewTrack;
  index: number;
  playing: boolean;
  onToggle: () => void;
}) {
  const length = formatTrackLength(track.duration);
  const art = <TrackArt index={index} size={40} src={track.coverArt} alt="" />;

  return (
    <li className="flex items-center gap-3 text-sm">
      {track.clipUrl ? (
        <button
          type="button"
          onClick={onToggle}
          // The art IS the button, with the icon over it — on a phone that's a
          // 40px target instead of a separate one squeezed beside it.
          className="relative shrink-0 rounded-md focus:outline-none focus-visible:ring-2 focus-visible:ring-white/60"
          aria-label={`${playing ? "Stop" : "Play"} a preview of ${track.title}`}
        >
          {art}
          <span
            className={`absolute inset-0 flex items-center justify-center rounded-md bg-black/50 text-white transition-opacity ${
              playing ? "opacity-100" : "opacity-80 hover:opacity-100"
            }`}
          >
            <PlayIcon playing={playing} />
          </span>
        </button>
      ) : (
        art
      )}
      <span className="min-w-0 flex-1 truncate text-[var(--theme-fg)]">{track.title}</span>
      {playing ? (
        <span className="shrink-0 text-xs text-white/40">preview</span>
      ) : (
        length && <span className="shrink-0 tabular-nums text-white/40">{length}</span>
      )}
    </li>
  );
}

/** What's on the card: art, who made it, and the actual track list. */
export function JuugPreviewCard({ preview }: { preview: JuugPreview }) {
  const count = preview.trackCount || preview.tracks.length;
  const runtime = totalTrackLength(preview.tracks);
  const listed = preview.tracks.slice(0, MAX_LISTED);
  const hidden = preview.tracks.length - listed.length;
  const anyClips = listed.some((t) => t.clipUrl);

  // One <audio> for the whole list, not one per row: several decoders alive at
  // once is what makes a phone stutter, and only one clip ever plays anyway.
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const [playingIndex, setPlayingIndex] = useState<number | null>(null);

  // Stop on unmount, so a clip doesn't keep playing under the next screen
  // after someone taps through to sign up.
  useEffect(() => () => {
    audioRef.current?.pause();
  }, []);

  function toggle(index: number, url: string) {
    const el = audioRef.current;
    if (!el) return;
    if (playingIndex === index) {
      el.pause();
      setPlayingIndex(null);
      return;
    }
    // Starting another track reuses the same element, which stops the first
    // one for free.
    el.src = url;
    el.currentTime = 0;
    setPlayingIndex(index);
    // Autoplay can be refused — a browser that hasn't seen enough interaction,
    // or a clip that 404s. Reset rather than leave a row looking like it's
    // playing silence.
    el.play().catch(() => setPlayingIndex(null));
  }

  return (
    <section className={`${CARD} space-y-4`} aria-label="What's on this card">
      <Hero src={preview.coverArt} />

      <div className="space-y-1">
        {preview.artistName && (
          <h2 className="text-xl font-bold leading-tight tracking-tight">
            {preview.artistName}
          </h2>
        )}
        <p className="text-sm text-white/50">
          {count} song{count === 1 ? "" : "s"}
          {runtime ? ` · ${runtime}` : ""}
        </p>
      </div>

      {listed.length > 0 && (
        <>
          <ol className="space-y-2">
            {listed.map((track, index) => (
              <TrackRow
                key={`${track.title}-${index}`}
                track={track}
                index={index}
                playing={playingIndex === index}
                onToggle={() => toggle(index, track.clipUrl)}
              />
            ))}
            {hidden > 0 && (
              <li className="pl-[52px] text-sm text-white/40">+ {hidden} more</li>
            )}
          </ol>
          {anyClips && (
            // Said once, plainly. Someone who taps a 10-second clip and hears
            // it stop should already know why, rather than wonder whether it
            // broke.
            <p className="text-xs text-white/35">
              Tap the artwork to hear 10 seconds. The full tracks are yours once
              you add them.
            </p>
          )}
        </>
      )}

      {/* preload="none": a card with six clips must not pull six files down
          on a phone before anyone has asked for one. */}
      <audio
        ref={audioRef}
        preload="none"
        onEnded={() => setPlayingIndex(null)}
        onError={() => setPlayingIndex(null)}
        className="hidden"
      />
    </section>
  );
}

/**
 * Holds the preview's footprint while it loads, so the form below doesn't jump
 * down the screen a moment after someone starts reaching for it.
 */
export function JuugPreviewSkeleton() {
  return (
    <section className={`${CARD} space-y-4`} aria-hidden>
      <div className="aspect-square w-full animate-pulse rounded-xl bg-white/10" />
      <div className="space-y-2">
        <div className="h-5 w-1/2 animate-pulse rounded bg-white/10" />
        <div className="h-4 w-1/4 animate-pulse rounded bg-white/10" />
      </div>
      <div className="space-y-2">
        {[0, 1, 2].map((i) => (
          <div key={i} className="flex items-center gap-3">
            <div className="h-10 w-10 shrink-0 animate-pulse rounded-md bg-white/10" />
            <div className="h-4 flex-1 animate-pulse rounded bg-white/10" />
          </div>
        ))}
      </div>
    </section>
  );
}
