"use client";

import { Suspense, useEffect, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import Link from "next/link";
import { ApiError, login, redeemToken, requestPasswordReset, signup } from "@/app/lib/api";
import { getAccessToken } from "@/app/lib/auth";
import { StatusCard } from "@/app/components/library-components/StatusCard";
import { JuugPreviewCard, JuugPreviewSkeleton } from "@/app/components/JuugPreviewCard";
import { fetchJuugPreview, formatUsedAt } from "@/app/lib/juug-preview";

export default function MusicV2Page() {
  return (
    <Suspense fallback={null}>
      <MusicV2Form />
    </Suspense>
  );
}

// Mirrors the backend's AccountSerializer.validate() (myapp/serializers.py),
// so obvious mistakes surface instantly under the right box instead of waiting
// on a round trip. The backend re-checks all of this regardless — this is only
// for faster feedback, not the source of truth.
const PASSWORD_RE = /^[a-zA-Z0-9_!@#$]{8,}$/;
const EMAIL_RE = /^[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9.-]+$/;

// Email is the only required field. This screen is reached by someone holding
// a card they already paid for, and it used to ask for a username, an 8-char
// password, an email and a 10-digit phone number before handing over music
// that was already theirs. A password here is opt-in; without one the account
// signs in by emailed link.
function validateSignupFields({ email, password }) {
  const errors = {};
  if (!EMAIL_RE.test(email)) {
    errors.email = "Enter a valid email address.";
  }
  if (password && !PASSWORD_RE.test(password)) {
    errors.password = password.length < 8
      ? "Password must be at least 8 characters long."
      : 'Only letters, numbers, and these special characters "_!@#$" are allowed in password.';
  }
  return errors;
}

function MusicV2Form() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const token = searchParams.get("token");

  // idle: show the form (default/not-applicable) | redeeming: already logged
  // in, picking up the token on the existing session | failed: that redeem
  // attempt errored, fall back to the form so they can still get the song
  // via a normal login
  const [redeemState, setRedeemState] = useState("idle");

  const [mode, setMode] = useState("signup"); // signup | login
  // One box for both modes: signing up it's an email, logging in it's an email
  // or a username, because LoginView resolves either.
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  // Signup only. Hidden until asked for, so the default path is one field.
  const [wantsPassword, setWantsPassword] = useState(false);
  // Login only: the emailed-link fallback, which is the ONLY way in for an
  // account created without a password.
  const [linkSending, setLinkSending] = useState(false);
  const [linkSent, setLinkSent] = useState(false);
  const [error, setError] = useState("");
  const [fieldErrors, setFieldErrors] = useState({});
  const [submitting, setSubmitting] = useState(false);

  // What's on the card, read from mp3juug. null means we couldn't find out,
  // which renders as "no preview" and never as "this card is bad".
  const [preview, setPreview] = useState(null);
  const [previewLoading, setPreviewLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  // Set when someone chooses to push past a card we believe is spent or
  // mid-redemption. Our read of that can be wrong — a stale pending row, a
  // redemption that half-failed — and nobody holding a real card should be
  // stuck on a screen that only says no.
  const [overrideCardState, setOverrideCardState] = useState(false);

  // Checked in an effect (client-only) rather than during initial state so
  // server and client render the same thing on first paint — getAccessToken
  // reads localStorage, which doesn't exist during SSR.
  useEffect(() => {
    if (!token || !getAccessToken()) return;
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setRedeemState("redeeming");
    redeemToken(token)
      .then(() => {
        router.push("/home?justJoined=1");
      })
      .catch((err) => {
        // A 401 here means the session we thought we had wasn't actually
        // valid — apiFetch already cleared it after the refresh attempt
        // also failed. Falling through to the signup/login form (instead
        // of the dead-end "failed" screen below, which wrongly claims
        // "you're still signed in") lets them create an account or log in
        // fresh; `token` is still in the URL, so either one still redeems
        // it via signup()/login() below.
        if (err instanceof ApiError && err.status === 401) {
          setRedeemState("idle");
          setError("Your session expired — sign up or log in to add this song.");
          return;
        }
        setRedeemState("failed");
        setError(err.message ?? "Something went wrong.");
      });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Fetched for everyone, including a fan who's already logged in and whose
  // add is in flight from the effect above — that redeem doesn't wait on
  // this, so it costs the happy path nothing, and it lets the "adding" and
  // "couldn't add" screens name the actual songs instead of "your song".
  useEffect(() => {
    if (!token) return;
    let cancelled = false;
    fetchJuugPreview(token)
      .then((result) => {
        if (cancelled) return;
        setPreview(result);
        setPreviewLoading(false);
      })
      .catch(() => {
        // fetchJuugPreview resolves null for every failure it knows about,
        // so this only fires on a bug in it — and a skeleton that never
        // resolves would be worse than no preview at all.
        if (!cancelled) setPreviewLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [token]);

  async function refreshPreview() {
    setRefreshing(true);
    try {
      setPreview(await fetchJuugPreview(token));
    } finally {
      setRefreshing(false);
    }
  }

  function toggleMode() {
    setError("");
    setFieldErrors({});
    setLinkSent(false);
    setMode((m) => (m === "signup" ? "login" : "signup"));
  }

  // The emailed link doubles as "set your first password" (see
  // PasswordResetConfirmView), which is what makes a passwordless signup
  // recoverable at all. Deliberately says the same thing whether or not the
  // account exists — the backend won't say either, and neither should this.
  async function sendSignInLink() {
    if (!email.trim()) {
      setFieldErrors({ email: "Enter your email first." });
      return;
    }
    setError("");
    setFieldErrors({});
    setLinkSending(true);
    try {
      await requestPasswordReset(email.trim());
      setLinkSent(true);
    } catch {
      setError("Could not send the link. Try again.");
    } finally {
      setLinkSending(false);
    }
  }

  function updateField(setter, name) {
    return (e) => {
      setter(e.target.value);
      if (fieldErrors[name]) {
        setFieldErrors((prev) => {
          const next = { ...prev };
          delete next[name];
          return next;
        });
      }
    };
  }

  async function handleSubmit(e) {
    e.preventDefault();
    setError("");
    setFieldErrors({});

    if (mode === "signup") {
      const clientErrors = validateSignupFields({ email, password: wantsPassword ? password : "" });
      if (Object.keys(clientErrors).length > 0) {
        setFieldErrors(clientErrors);
        return;
      }
    }

    setSubmitting(true);
    try {
      if (mode === "signup") {
        await signup(email.trim(), wantsPassword ? password : undefined, token);
      } else {
        await login(email.trim(), password, token);
      }
      // The song this token references is attached by mp3juug.com in a
      // separate, async server-to-server call that isn't guaranteed to have
      // finished yet — justJoined tells /home to poll briefly instead of
      // possibly rendering an empty library.
      router.push("/home?justJoined=1");
    } catch (err) {
      const message = err.message ?? "Something went wrong.";
      const serverFields = err instanceof ApiError ? err.fields : undefined;
      // This address already has an account. A fan holding a card can't act on
      // that as an error, so move them into login with the email they just
      // typed still in the box — and point at the emailed link, since they may
      // have signed up without a password and have none to remember.
      if (mode === "signup" && serverFields?.email?.toLowerCase().includes("already has an account")) {
        setMode("login");
        setPassword("");
        setWantsPassword(false);
        setError("You already have an account with that email — log in below, or have us email you a link.");
      } else if (mode === "signup" && serverFields?.username?.toLowerCase().includes("already taken")) {
        setMode("login");
        setPassword("");
        setError("You already have an account with that username — log in below to add this song to your library.");
      } else if (mode === "signup" && serverFields) {
        setFieldErrors(serverFields);
      } else {
        // Login errors intentionally stay generic (not tied to username vs.
        // password) so a failed attempt doesn't reveal which one was wrong.
        setError(message);
      }
    } finally {
      setSubmitting(false);
    }
  }

  if (!token) {
    return (
      <div className="flex min-h-dvh flex-col items-center justify-center px-6 py-12 text-center text-[var(--theme-fg)]">
        <div className="mx-auto w-full max-w-sm space-y-3 rounded-2xl border border-white/10 bg-[rgb(var(--theme-bg-rgb)/70%)] p-6 shadow-2xl backdrop-blur-xl">
          <h1 className="text-xl font-bold tracking-tight">Invalid link</h1>
          <p className="text-sm text-white/60">
            This link is invalid or missing its token. Ask for a new one.
          </p>
        </div>
      </div>
    );
  }

  if (redeemState === "redeeming") {
    const adding = preview?.trackCount ?? 0;
    return (
      <StatusCard>
        {adding > 0
          ? `Adding ${adding} song${adding === 1 ? "" : "s"} to your library...`
          : "Adding your song to your library..."}
      </StatusCard>
    );
  }

  // Falling through to the signup/login form below would show it to someone
  // who's already logged in — confusing, since they already have an
  // account. They got here with a valid session, so send them somewhere
  // useful instead of a form asking them to sign up again.
  if (redeemState === "failed") {
    return (
      <div className="flex min-h-dvh flex-col items-center justify-center px-6 py-12 text-center text-[var(--theme-fg)]">
        <div className="mx-auto w-full max-w-sm space-y-3 rounded-2xl border border-white/10 bg-[rgb(var(--theme-bg-rgb)/70%)] p-6 shadow-2xl backdrop-blur-xl">
          <h1 className="text-xl font-bold tracking-tight">Couldn&apos;t add that song</h1>
          <p className="text-sm text-red-400">{error}</p>
          <p className="text-sm text-white/60">
            You&apos;re still signed in — try opening the link again, or check your
            library in case it actually went through.
          </p>
          {preview?.status === "used" && (
            <p className="text-sm text-white/60">
              This card reads as already redeemed
              {formatUsedAt(preview.usedAt) ? ` on ${formatUsedAt(preview.usedAt)}` : ""},
              which would explain it.
            </p>
          )}
          <Link
            href="/home"
            className="mt-2 inline-block w-full rounded-lg py-2.5 text-center font-medium text-white"
            style={{ backgroundColor: "var(--theme-accent)" }}
          >
            Go to your library
          </Link>
        </div>
      </div>
    );
  }

  // A spent card, surfaced before the form instead of after it. This was the
  // costliest screen we didn't have: there was no way to learn a card was
  // dead without signing up first, so we took someone's details and then
  // told them there was nothing to give them.
  if (!overrideCardState && preview?.status === "used") {
    const when = formatUsedAt(preview.usedAt);
    return (
      <div className="flex min-h-dvh flex-col px-6 py-12 text-[var(--theme-fg)]">
        <div className="mx-auto my-auto w-full max-w-sm space-y-4">
          <JuugPreviewCard preview={preview} />
          <div className="space-y-3 rounded-2xl border border-white/10 bg-[rgb(var(--theme-bg-rgb)/70%)] p-6 shadow-2xl backdrop-blur-xl">
            <h1 className="text-xl font-bold tracking-tight">This card has been used</h1>
            <p className="text-sm text-white/60">
              {when
                ? `These songs were added to a library on ${when}.`
                : "These songs have already been added to a library."}{" "}
              Each card works once.
            </p>
            <p className="text-sm text-white/60">
              If that was you, they&apos;re already in your library.
            </p>
            <Link
              href="/login"
              className="mt-1 inline-block w-full rounded-lg py-2.5 text-center font-medium text-white"
              style={{ backgroundColor: "var(--theme-accent)" }}
            >
              Log in to your library
            </Link>
            <button
              type="button"
              onClick={() => setOverrideCardState(true)}
              className="w-full text-center text-sm text-white/50"
            >
              Use this card anyway
            </button>
          </div>
        </div>
      </div>
    );
  }

  // A claim on this card is in flight — nearly always the same person in a
  // second tab or on a double tap. "Wait a moment" is the truth; "already
  // used" would be a lie that costs them the card.
  if (!overrideCardState && preview?.status === "processing") {
    return (
      <div className="flex min-h-dvh flex-col px-6 py-12 text-[var(--theme-fg)]">
        <div className="mx-auto my-auto w-full max-w-sm space-y-4">
          <JuugPreviewCard preview={preview} />
          <div className="space-y-3 rounded-2xl border border-white/10 bg-[rgb(var(--theme-bg-rgb)/70%)] p-6 shadow-2xl backdrop-blur-xl">
            <h1 className="text-xl font-bold tracking-tight">Already on its way</h1>
            <p className="text-sm text-white/60">
              This card is being redeemed right now. Give it a few seconds, then
              check again.
            </p>
            <button
              type="button"
              onClick={refreshPreview}
              disabled={refreshing}
              className="w-full rounded-lg py-2.5 font-medium text-white disabled:opacity-50"
              style={{ backgroundColor: "var(--theme-accent)" }}
            >
              {refreshing ? "Checking..." : "Check again"}
            </button>
            <button
              type="button"
              onClick={() => setOverrideCardState(true)}
              className="w-full text-center text-sm text-white/50"
            >
              Sign up or log in anyway
            </button>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="flex min-h-dvh flex-col px-6 py-12 text-[var(--theme-fg)]">
      <div className="mx-auto my-auto w-full max-w-sm space-y-4">
        {previewLoading ? (
          <JuugPreviewSkeleton />
        ) : (
          preview && <JuugPreviewCard preview={preview} />
        )}
        <form
          onSubmit={handleSubmit}
          className="space-y-5 rounded-2xl border border-white/10 bg-[rgb(var(--theme-bg-rgb)/70%)] p-6 shadow-2xl backdrop-blur-xl"
        >
          <div className="flex items-start justify-between gap-3">
            <h1 className="text-2xl font-bold tracking-tight">
              {mode === "signup" ? "Create your account" : "Log in"}
            </h1>
            <button
              type="button"
              onClick={toggleMode}
              className="shrink-0 pt-1 text-right text-xs font-medium text-white/50 underline-offset-2 hover:underline"
            >
              {mode === "signup" ? "Already have an account? Log in" : "New here? Sign up"}
            </button>
          </div>

          <div className="space-y-1">
            <label htmlFor="email" className="text-sm text-white/60">
              {mode === "signup" ? "Email" : "Email or username"}
            </label>
            <input
              id="email"
              name="email"
              // Not type="email" when logging in: a username is valid here too,
              // and the browser would refuse to submit it.
              type={mode === "signup" ? "email" : "text"}
              autoComplete={mode === "signup" ? "email" : "username"}
              autoCapitalize="none"
              autoCorrect="off"
              spellCheck={false}
              value={email}
              onChange={updateField(setEmail, "email")}
              required
              aria-invalid={!!fieldErrors.email}
              aria-describedby={fieldErrors.email ? "email-error" : undefined}
              className={`w-full rounded-lg border bg-white/10 px-3 py-2.5 text-base outline-none focus:border-white/50 ${fieldErrors.email ? "border-red-400/70" : "border-white/20"}`}
            />
            {fieldErrors.email && (
              <p id="email-error" role="alert" className="text-sm text-red-400">
                {fieldErrors.email}
              </p>
            )}
          </div>

          {mode === "login" || wantsPassword ? (
            <div className="space-y-1">
              <label htmlFor="password" className="text-sm text-white/60">
                Password
              </label>
              <input
                id="password"
                name="password"
                type="password"
                autoComplete={mode === "signup" ? "new-password" : "current-password"}
                value={password}
                onChange={updateField(setPassword, "password")}
                // Optional on signup by definition — required would defeat the
                // point of offering it.
                required={mode === "login"}
                aria-invalid={!!fieldErrors.password}
                aria-describedby={fieldErrors.password ? "password-error" : undefined}
                className={`w-full rounded-lg border bg-white/10 px-3 py-2.5 text-base outline-none focus:border-white/50 ${fieldErrors.password ? "border-red-400/70" : "border-white/20"}`}
              />
              {fieldErrors.password && (
                <p id="password-error" role="alert" className="text-sm text-red-400">
                  {fieldErrors.password}
                </p>
              )}
              {mode === "signup" && (
                <button
                  type="button"
                  onClick={() => {
                    setWantsPassword(false);
                    setPassword("");
                    setFieldErrors((prev) => {
                      const next = { ...prev };
                      delete next.password;
                      return next;
                    });
                  }}
                  className="text-xs text-white/50 underline-offset-2 hover:underline"
                >
                  Never mind — don&apos;t set one
                </button>
              )}
            </div>
          ) : (
            <button
              type="button"
              onClick={() => setWantsPassword(true)}
              className="text-xs text-white/50 underline-offset-2 hover:underline"
            >
              Set a password (optional)
            </button>
          )}

          {mode === "login" && (
            linkSent ? (
              <p className="text-sm text-white/60">
                If that account exists, we&apos;ve sent a sign-in link to its email —
                one per account, if the address has more than one. Open it on this
                device and your card will still be waiting.
              </p>
            ) : (
              <button
                type="button"
                onClick={sendSignInLink}
                disabled={linkSending}
                className="text-xs text-white/50 underline-offset-2 hover:underline disabled:opacity-50"
              >
                {linkSending ? "Sending..." : "Forgot it, or never set one? Email me a sign-in link"}
              </button>
            )
          )}

          {error && <p className="text-sm text-red-400">{error}</p>}

          <button
            type="submit"
            disabled={submitting}
            className="w-full rounded-lg py-2.5 font-medium text-white disabled:opacity-50"
            style={{ backgroundColor: "var(--theme-accent)" }}
          >
            {submitting
              ? mode === "signup"
                ? "Creating account..."
                : "Logging in..."
              : mode === "signup"
                ? preview
                  ? "Add to my library"
                  : "Create account"
                : "Log in"}
          </button>

          <button
            type="button"
            onClick={toggleMode}
            className="w-full text-center text-sm text-white/50"
          >
            {mode === "signup"
              ? "Already have an account? Log in instead"
              : "New here? Create an account instead"}
          </button>
        </form>
      </div>
    </div>
  );
}
