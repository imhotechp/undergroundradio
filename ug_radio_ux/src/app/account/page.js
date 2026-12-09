"use client";

import { useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { deleteAccount, getMe, setPassword, updateTheme, updateUsername } from "@/app/lib/api";
import { useAuthedData } from "@/app/lib/useAuthedData";
import { clearTokens } from "@/app/lib/auth";
import { FloatingPanel } from "@/app/components/library-components/FloatingPanel";
import { StatusCard } from "@/app/components/library-components/StatusCard";
import { Toggle } from "@/app/components/library-components/Toggle";
import { gradientForIndex } from "@/app/components/library-components/track-art";
import { ChevronRightIcon } from "@/app/components/library-components/icons";
import {
  loadNotificationPreferences,
  saveNotificationPreferences,
} from "@/app/lib/notification-preferences";
import {
  DEFAULT_THEME,
  applyTheme,
  loadTheme,
  mergeTheme,
  saveTheme,
} from "@/app/lib/theme-preferences";

function SectionLabel({ children }) {
  return (
    <p className="px-4 pb-2 pt-6 text-xs font-semibold uppercase tracking-wide text-white/35">
      {children}
    </p>
  );
}

function SettingsGroup({ children }) {
  return <div className="mx-4 overflow-hidden rounded-2xl bg-white/5">{children}</div>;
}

function SettingsRow({ label, value, onClick, children }) {
  const interactive = Boolean(onClick);
  const Comp = interactive ? "button" : "div";
  return (
    <Comp
      type={interactive ? "button" : undefined}
      onClick={onClick}
      className={`flex w-full items-center justify-between gap-3 border-b border-white/5 px-4 py-3 text-left last:border-none ${
        interactive ? "active:bg-white/10" : ""
      }`}
    >
      <span className="text-[15px] text-[var(--theme-fg)]">{label}</span>
      {children ?? (
        <span className="flex items-center gap-1 text-sm text-white/40">
          {value}
          {interactive && <ChevronRightIcon />}
        </span>
      )}
    </Comp>
  );
}

function EditableRow({
  label,
  value,
  editing,
  draft,
  error,
  saving,
  inputRef,
  onStartEdit,
  onDraftChange,
  onCommit,
  onCancel,
}) {
  if (!editing) {
    return <SettingsRow label={label} value={value} onClick={onStartEdit} />;
  }
  return (
    <div className="border-b border-white/5 px-4 py-3 last:border-none">
      <div className="flex items-center justify-between gap-3">
        <span className="text-[15px] text-[var(--theme-fg)]">{label}</span>
        <input
          ref={inputRef}
          value={draft}
          onChange={(e) => onDraftChange(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter") onCommit();
            if (e.key === "Escape") onCancel();
          }}
          onBlur={onCommit}
          disabled={saving}
          maxLength={20}
          autoCapitalize="none"
          autoCorrect="off"
          spellCheck={false}
          className="w-40 rounded-lg bg-white/10 px-2 py-1 text-right text-sm text-[var(--theme-fg)] outline-none focus:ring-1 focus:ring-white/30"
        />
      </div>
      {error && <p className="pt-1 text-right text-xs text-red-400">{error}</p>}
    </div>
  );
}

// Deliberately not an EditableRow: that one commits on blur, which is fine
// for a username and wrong for a form where moving between two password boxes
// would submit a half-filled one. Explicit Save, and the current password is
// asked for only when there is one.
function PasswordRow({ hasPassword }) {
  const [open, setOpen] = useState(false);
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const [done, setDone] = useState(false);
  // Tracked locally so the row reads correctly straight after saving, without
  // refetching the profile just to learn what we already know.
  const [hasOne, setHasOne] = useState(hasPassword);

  function close() {
    setOpen(false);
    setCurrent("");
    setNext("");
    setError("");
  }

  async function save() {
    if (!next) {
      setError("Enter a new password.");
      return;
    }
    setError("");
    setSaving(true);
    try {
      await setPassword(next, hasOne ? current : undefined);
      setHasOne(true);
      setDone(true);
      close();
    } catch (err) {
      // The backend attaches these per field; either is worth showing as-is
      // rather than flattened into something vaguer.
      setError(
        err?.fields?.current_password ??
        err?.fields?.new_password ??
        err?.message ??
        "Could not save that password.",
      );
    } finally {
      setSaving(false);
    }
  }

  if (!open) {
    return (
      <>
        <SettingsRow
          label="Password"
          value={hasOne ? "Change" : "Not set"}
          onClick={() => { setDone(false); setOpen(true); }}
        />
        {done && (
          <p className="px-4 pb-3 text-xs text-white/50">Password saved.</p>
        )}
      </>
    );
  }

  return (
    <div className="space-y-2 border-b border-white/5 px-4 py-3 last:border-none">
      <span className="text-[15px] text-[var(--theme-fg)]">
        {hasOne ? "Change password" : "Set a password"}
      </span>
      {!hasOne && (
        <p className="text-xs text-white/50">
          You signed up without one. Setting a password means you can log in
          without waiting on an emailed link.
        </p>
      )}
      {hasOne && (
        <input
          type="password"
          autoComplete="current-password"
          placeholder="Current password"
          value={current}
          onChange={(e) => setCurrent(e.target.value)}
          disabled={saving}
          className="w-full rounded-lg bg-white/10 px-3 py-2 text-sm text-[var(--theme-fg)] outline-none focus:ring-1 focus:ring-white/30"
        />
      )}
      <input
        type="password"
        autoComplete="new-password"
        placeholder={hasOne ? "New password" : "Password"}
        value={next}
        onChange={(e) => setNext(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter") save();
          if (e.key === "Escape") close();
        }}
        disabled={saving}
        className="w-full rounded-lg bg-white/10 px-3 py-2 text-sm text-[var(--theme-fg)] outline-none focus:ring-1 focus:ring-white/30"
      />
      {error && <p role="alert" className="text-xs text-red-400">{error}</p>}
      <div className="flex gap-2 pt-1">
        <button
          type="button"
          onClick={save}
          disabled={saving}
          className="rounded-lg px-3 py-1.5 text-sm font-medium text-white disabled:opacity-50"
          style={{ backgroundColor: "var(--theme-accent)" }}
        >
          {saving ? "Saving..." : "Save"}
        </button>
        <button
          type="button"
          onClick={close}
          disabled={saving}
          className="rounded-lg bg-white/10 px-3 py-1.5 text-sm text-[var(--theme-fg)] disabled:opacity-50"
        >
          Cancel
        </button>
      </div>
    </div>
  );
}

function ColorField({ label, value, onChange }) {
  return (
    <div className="flex w-full items-center justify-between gap-3 border-b border-white/5 px-4 py-3 last:border-none">
      <span className="text-[15px] text-[var(--theme-fg)]">{label}</span>
      <div className="relative h-8 w-8 shrink-0">
        <span
          className="pointer-events-none absolute inset-0 rounded-full border border-white/20"
          style={{ backgroundColor: value }}
        />
        <input
          type="color"
          value={value}
          onChange={(e) => onChange(e.target.value)}
          aria-label={label}
          className="absolute inset-0 h-full w-full cursor-pointer opacity-0"
        />
      </div>
    </div>
  );
}

// Deleting the account for good. Collapsed behind its own tap, and then
// behind typing the username, because there is no undo and nothing to
// restore from — the same reason the backend checks the typed name rather
// than trusting this screen to have asked.
function DeleteAccountRow({ username, onDeleted }) {
  const [open, setOpen] = useState(false);
  const [typed, setTyped] = useState("");
  const [error, setError] = useState("");
  const [deleting, setDeleting] = useState(false);

  // Matched the way the backend matches it, so the button enables exactly
  // when the request would be accepted.
  const matches = typed.trim().toLowerCase() === (username ?? "").toLowerCase();

  function close() {
    setOpen(false);
    setTyped("");
    setError("");
  }

  async function confirm() {
    if (!matches) return;
    setError("");
    setDeleting(true);
    try {
      await deleteAccount(typed.trim());
      onDeleted();
    } catch (err) {
      setError(err?.message ?? "Could not delete the account.");
      setDeleting(false);
    }
    // No finally: on success the component unmounts with the route change,
    // and clearing `deleting` would be a setState on a gone component.
  }

  if (!open) {
    return (
      <div className="px-4 pt-3">
        <button
          type="button"
          onClick={() => setOpen(true)}
          className="w-full rounded-2xl bg-white/5 py-3 text-center text-[15px] font-medium text-red-400"
        >
          Delete Account
        </button>
      </div>
    );
  }

  return (
    <div className="mx-4 mt-3 space-y-2 rounded-2xl bg-white/5 p-4">
      <p className="text-[15px] font-medium text-red-400">Delete this account</p>
      <p className="text-xs text-white/50">
        Your playlists go with it and this cannot be undone. The songs
        themselves stay with the artists who uploaded them.
      </p>
      <p className="text-xs text-white/50">
        Type <span className="font-medium text-[var(--theme-fg)]">{username}</span> to confirm.
      </p>
      <input
        type="text"
        autoComplete="off"
        autoCapitalize="none"
        spellCheck={false}
        placeholder={username}
        value={typed}
        onChange={(e) => setTyped(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter" && matches) confirm();
          if (e.key === "Escape") close();
        }}
        disabled={deleting}
        className="w-full rounded-lg bg-white/10 px-3 py-2 text-sm text-[var(--theme-fg)] outline-none focus:ring-1 focus:ring-white/30"
      />
      {error && <p role="alert" className="text-xs text-red-400">{error}</p>}
      <div className="flex gap-2 pt-1">
        <button
          type="button"
          onClick={confirm}
          disabled={!matches || deleting}
          className="rounded-lg bg-red-500 px-3 py-1.5 text-sm font-medium text-white disabled:opacity-40"
        >
          {deleting ? "Deleting..." : "Delete forever"}
        </button>
        <button
          type="button"
          onClick={close}
          disabled={deleting}
          className="rounded-lg bg-white/10 px-3 py-1.5 text-sm text-[var(--theme-fg)] disabled:opacity-50"
        >
          Cancel
        </button>
      </div>
    </div>
  );
}

export default function AccountPage() {
  const router = useRouter();
  const { status, data: profile, error } = useAuthedData(getMe, []);
  const [prefs, setPrefs] = useState(() => loadNotificationPreferences());
  const [theme, setTheme] = useState(() => loadTheme());
  const themeSyncTimeoutRef = useRef(null);

  const [usernameOverride, setUsernameOverride] = useState(null);
  const [usernameEditing, setUsernameEditing] = useState(false);
  const [usernameDraft, setUsernameDraft] = useState("");
  const [usernameError, setUsernameError] = useState("");
  const [usernameSaving, setUsernameSaving] = useState(false);
  const usernameInputRef = useRef(null);

  const displayedUsername = usernameOverride ?? profile?.username;

  // reconcile with the account's saved theme once it loads — more reliable
  // than the local cache alone, since this is the actual settings UI.
  useEffect(() => {
    if (profile?.theme && Object.keys(profile.theme).length > 0) {
      const merged = mergeTheme(profile.theme);
      // syncing an external async source (the fetched profile) into
      // editable local state, gated on profile actually changing — not a
      // value that could be derived directly during render instead
      // eslint-disable-next-line react-hooks/set-state-in-effect
      setTheme(merged);
      applyTheme(merged);
      saveTheme(merged);
    }
  }, [profile]);

  function updatePref(key, value) {
    const next = { ...prefs, [key]: value };
    setPrefs(next);
    saveNotificationPreferences(next);
  }

  function updateThemeField(key, value) {
    const next = { ...theme, [key]: value };
    setTheme(next);
    applyTheme(next);
    saveTheme(next);

    // native color inputs can fire onChange continuously while dragging —
    // apply/save locally on every event for instant feedback, but debounce
    // the network write so we're not hammering the API mid-drag
    clearTimeout(themeSyncTimeoutRef.current);
    themeSyncTimeoutRef.current = setTimeout(() => {
      updateTheme({ [key]: value }).catch(() => {});
    }, 500);
  }

  function handleResetTheme() {
    clearTimeout(themeSyncTimeoutRef.current);
    setTheme(DEFAULT_THEME);
    applyTheme(DEFAULT_THEME);
    saveTheme(DEFAULT_THEME);
    updateTheme(DEFAULT_THEME).catch(() => {});
  }

  function handleSignOut() {
    clearTokens();
    router.replace("/login");
  }

  function startEditUsername() {
    setUsernameDraft(displayedUsername ?? "");
    setUsernameError("");
    setUsernameEditing(true);
  }

  function cancelEditUsername() {
    setUsernameEditing(false);
    setUsernameError("");
  }

  async function commitUsername() {
    const next = usernameDraft.trim().toLowerCase();
    if (!next || next === displayedUsername) {
      setUsernameEditing(false);
      return;
    }
    setUsernameSaving(true);
    setUsernameError("");
    try {
      const result = await updateUsername(next);
      setUsernameOverride(result.username);
      setUsernameEditing(false);
    } catch (err) {
      setUsernameError(err instanceof Error ? err.message : "Something went wrong.");
    } finally {
      setUsernameSaving(false);
    }
  }

  useEffect(() => {
    if (usernameEditing) usernameInputRef.current?.focus();
  }, [usernameEditing]);

  if (status === "loading") return <StatusCard>Loading account...</StatusCard>;
  if (status === "error") return <StatusCard tone="error">{error}</StatusCard>;

  const initial = displayedUsername?.[0]?.toUpperCase() ?? "?";

  return (
    <FloatingPanel>
      <header className="shrink-0 border-b border-white/5 bg-[rgb(var(--theme-bg-rgb)/25%)] px-4 pb-3 pt-5 backdrop-blur-md">
        <h1 className="text-3xl font-bold tracking-tight text-[var(--theme-fg)]">Account</h1>
      </header>

      <div className="flex-1 overflow-y-auto pb-6">
        <div className="flex items-center gap-3 px-4 pt-5">
          <div
            className="flex h-14 w-14 shrink-0 items-center justify-center rounded-full text-xl font-semibold text-white"
            style={{ backgroundImage: gradientForIndex(0) }}
          >
            {initial}
          </div>
          <div className="min-w-0">
            <p className="truncate text-lg font-semibold text-[var(--theme-fg)]">
              {displayedUsername}
            </p>
            <p className="truncate text-sm text-white/40">{profile.email}</p>
          </div>
        </div>

        <SectionLabel>Appearance</SectionLabel>
        <SettingsGroup>
          <ColorField
            label="Background"
            value={theme.bg}
            onChange={(v) => updateThemeField("bg", v)}
          />
          <ColorField label="Font" value={theme.fg} onChange={(v) => updateThemeField("fg", v)} />
          <ColorField
            label="Nav Bar"
            value={theme.navBg}
            onChange={(v) => updateThemeField("navBg", v)}
          />
          <ColorField
            label="Nav Bar Accent"
            value={theme.accent}
            onChange={(v) => updateThemeField("accent", v)}
          />
          <SettingsRow label="Reset to Default" onClick={handleResetTheme} />
        </SettingsGroup>

        <SectionLabel>Notifications</SectionLabel>
        <SettingsGroup>
          <SettingsRow label="Push Notifications">
            <Toggle
              checked={prefs.push}
              onChange={(v) => updatePref("push", v)}
              label="Push Notifications"
            />
          </SettingsRow>
          <SettingsRow label="New Releases">
            <Toggle
              checked={prefs.newReleases}
              onChange={(v) => updatePref("newReleases", v)}
              label="New Releases"
            />
          </SettingsRow>
          <SettingsRow label="Playlist Updates">
            <Toggle
              checked={prefs.playlistUpdates}
              onChange={(v) => updatePref("playlistUpdates", v)}
              label="Playlist Updates"
            />
          </SettingsRow>
        </SettingsGroup>

        <SectionLabel>Account</SectionLabel>
        <SettingsGroup>
          <EditableRow
            label="Username"
            value={displayedUsername}
            editing={usernameEditing}
            draft={usernameDraft}
            error={usernameError}
            saving={usernameSaving}
            inputRef={usernameInputRef}
            onStartEdit={startEditUsername}
            onDraftChange={setUsernameDraft}
            onCommit={commitUsername}
            onCancel={cancelEditUsername}
          />
          <SettingsRow label="Email" value={profile.email} />
          <SettingsRow label="Phone Number" value={profile.phone_number || "Not set"} />
          <PasswordRow hasPassword={profile.has_password !== false} />
        </SettingsGroup>

        <div className="px-4 pt-6">
          <button
            type="button"
            onClick={handleSignOut}
            className="w-full rounded-2xl bg-white/5 py-3 text-center text-[15px] font-medium"
            style={{ color: "var(--theme-accent)" }}
          >
            Sign Out
          </button>
        </div>

        <DeleteAccountRow
          username={displayedUsername}
          onDeleted={() => {
            // Same exit as signing out: the tokens are dead either way, and
            // every other route would bounce off a 401 on its first fetch.
            clearTokens();
            router.replace("/login");
          }}
        />
      </div>
    </FloatingPanel>
  );
}
