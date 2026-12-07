"use client";

import { TrackArt, gradientForIndex } from "@/app/components/library-components/track-art";
import {
  formatTrackLength,
  totalTrackLength,
  type JuugPreview,
} from "@/app/lib/juug-preview";

// A long juug would push the signup form off the bottom of a phone screen,
// and the point of the preview is that both are visible at once. Six is
// enough to prove there's a real record here; the count carries the rest.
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

/** What's on the card: art, who made it, and the actual track list. */
export function JuugPreviewCard({ preview }: { preview: JuugPreview }) {
  const count = preview.trackCount || preview.tracks.length;
  const runtime = totalTrackLength(preview.tracks);
  const listed = preview.tracks.slice(0, MAX_LISTED);
  const hidden = preview.tracks.length - listed.length;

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
        <ol className="space-y-2">
          {listed.map((track, index) => {
            const length = formatTrackLength(track.duration);
            return (
              <li
                key={`${track.title}-${index}`}
                className="flex items-center gap-3 text-sm"
              >
                <TrackArt
                  index={index}
                  size={40}
                  src={track.coverArt}
                  alt=""
                />
                <span className="min-w-0 flex-1 truncate text-[var(--theme-fg)]">
                  {track.title}
                </span>
                {length && (
                  <span className="shrink-0 tabular-nums text-white/40">{length}</span>
                )}
              </li>
            );
          })}
          {hidden > 0 && (
            <li className="pl-[52px] text-sm text-white/40">
              + {hidden} more
            </li>
          )}
        </ol>
      )}
    </section>
  );
}

/**
 * Holds the preview's footprint while it loads, so the form below doesn't
 * jump down the screen a moment after someone starts reaching for it.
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
