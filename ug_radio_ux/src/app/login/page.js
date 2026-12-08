"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import Link from "next/link";
import { login, requestPasswordReset } from "@/app/lib/api";

export default function LoginPage() {
  const router = useRouter();
  // Email or username: LoginView resolves either, and an account created by
  // redeeming a card never chose a username — it was derived from the address,
  // so the address is the only thing its owner knows.
  const [identifier, setIdentifier] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [linkSending, setLinkSending] = useState(false);
  const [linkSent, setLinkSent] = useState(false);

  async function handleSubmit(e) {
    e.preventDefault();
    setError("");
    setSubmitting(true);
    try {
      await login(identifier.trim(), password);
      router.push("/home");
    } catch (err) {
      setError(err.message ?? "Login failed.");
    } finally {
      setSubmitting(false);
    }
  }

  // The way in for an account with no password, which this page otherwise has
  // no path for at all: the form demands one, and nothing it accepts can ever
  // match an unusable password. Says the same thing whether or not the account
  // exists, matching what the endpoint will admit to.
  async function sendSignInLink() {
    if (!identifier.trim()) {
      setError("Enter your email or username first.");
      return;
    }
    setError("");
    setLinkSending(true);
    try {
      await requestPasswordReset(identifier.trim());
      setLinkSent(true);
    } catch {
      setError("Could not send the link. Try again.");
    } finally {
      setLinkSending(false);
    }
  }

  return (
    <div className="flex min-h-dvh flex-col justify-center px-6 py-12 text-[var(--theme-fg)]">
      <form
        onSubmit={handleSubmit}
        className="mx-auto w-full max-w-sm space-y-5 rounded-2xl border border-white/10 bg-[rgb(var(--theme-bg-rgb)/70%)] p-6 shadow-2xl backdrop-blur-xl"
      >
        <h1 className="text-2xl font-bold tracking-tight">Log in</h1>

        <div className="space-y-1">
          <label htmlFor="identifier" className="text-sm text-white/60">
            Email or username
          </label>
          <input
            id="identifier"
            name="identifier"
            // Not type="email": a username is equally valid here, and the
            // browser would refuse to submit one.
            type="text"
            autoComplete="username"
            autoCapitalize="none"
            autoCorrect="off"
            spellCheck={false}
            value={identifier}
            onChange={(e) => setIdentifier(e.target.value)}
            required
            className="w-full rounded-lg border border-white/20 bg-white/10 px-3 py-2.5 text-base outline-none focus:border-white/50"
          />
        </div>

        <div className="space-y-1">
          <label htmlFor="password" className="text-sm text-white/60">
            Password
          </label>
          <input
            id="password"
            name="password"
            type="password"
            autoComplete="current-password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            // Required for THIS path only — submitting the form means logging
            // in with a password. Someone who hasn't got one uses the link
            // below, which doesn't submit.
            required
            className="w-full rounded-lg border border-white/20 bg-white/10 px-3 py-2.5 text-base outline-none focus:border-white/50"
          />
        </div>

        {error && <p className="text-sm text-red-400">{error}</p>}

        <button
          type="submit"
          disabled={submitting}
          className="w-full rounded-lg py-2.5 font-medium text-white disabled:opacity-50"
          style={{ backgroundColor: "var(--theme-accent)" }}
        >
          {submitting ? "Logging in..." : "Log in"}
        </button>

        {linkSent ? (
          <p className="text-center text-sm text-white/60">
            If that account exists, we&apos;ve sent a sign-in link to its email —
            one per account, if the address has more than one.
          </p>
        ) : (
          <button
            type="button"
            onClick={sendSignInLink}
            disabled={linkSending}
            className="block w-full text-center text-sm text-white/50 underline-offset-2 hover:underline disabled:opacity-50"
          >
            {linkSending ? "Sending..." : "No password, or forgot it? Email me a sign-in link"}
          </button>
        )}

        <Link href="/forgot-password" className="block text-center text-sm text-white/50">
          Forgot password?
        </Link>
      </form>
    </div>
  );
}
