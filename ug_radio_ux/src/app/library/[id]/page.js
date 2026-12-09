"use client";

import { useState } from "react";
import { useParams } from "next/navigation";
import { getPlaylist } from "@/app/lib/api";
import { useAuthedData } from "@/app/lib/useAuthedData";
import { LibraryScreen } from "@/app/components/library-components/LibraryScreen";
import { PlaylistNameEditor } from "@/app/components/library-components/PlaylistNameEditor";
import { StatusCard } from "@/app/components/library-components/StatusCard";

export default function PlaylistDetailPage() {
  const { id } = useParams();
  const { status, data: playlist, error } = useAuthedData(() => getPlaylist(id), [id]);
  // An override for the fetched name, so a rename shows at once instead of
  // waiting on a refetch. Stored with the id it belongs to: this component
  // stays mounted when you navigate from one playlist to another, and a bare
  // string would then caption the second playlist with the first one's new
  // name. Derived rather than synced in an effect.
  const [renamed, setRenamed] = useState(null);

  if (status === "loading") return <StatusCard>Loading playlist...</StatusCard>;
  if (status === "error") return <StatusCard tone="error">{error}</StatusCard>;

  const mine = renamed && String(renamed.id) === String(id);
  const shown = (mine ? renamed.name : playlist?.name) ?? "Playlist";

  return (
    <LibraryScreen
      tracks={playlist?.songs ?? []}
      title={shown}
      backHref="/library"
      headerAction={
        playlist ? (
          <PlaylistNameEditor
            id={playlist.id}
            name={shown}
            originalName={playlist.original_name}
            onRenamed={(next) => setRenamed({ id, name: next })}
          />
        ) : null
      }
    />
  );
}
