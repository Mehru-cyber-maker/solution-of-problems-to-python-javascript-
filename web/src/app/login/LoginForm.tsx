"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState, type FormEvent } from "react";

import { Brand } from "@/components/shell/Brand";
import { Icon } from "@/components/ui/Icon";
import { useAuth } from "@/lib/auth/AuthProvider";
import { DEMO_ACCOUNTS } from "@/lib/auth/mock";
import { safeNext } from "@/lib/auth/roles";
import { AuthError } from "@/lib/auth/types";

/** Where to go after signing in: the guarded page that sent us here, same-site paths only. */
const nextPath = () => safeNext(new URLSearchParams(window.location.search).get("next"));

export function LoginForm() {
  const auth = useAuth();
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (auth.ready && auth.session) router.replace(nextPath());
  }, [auth.ready, auth.session, router]);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await auth.login(email, password);
      router.replace(nextPath());
    } catch (err) {
      setError(err instanceof AuthError ? err.message : "Sign-in failed.");
      setBusy(false);
    }
  };

  return (
    <div className="glass-strong w-full max-w-md p-6 sm:p-8">
      <Brand />
      <h1 className="mt-6 font-display text-3xl font-semibold tracking-tight">Sign in</h1>
      <p className="mt-1 text-ink-muted">
        Analysts read and investigate; admins also approve blocks.
      </p>
      <form onSubmit={submit} className="mt-6 flex flex-col gap-4" noValidate>
        <label className="flex flex-col gap-1.5 text-sm">
          <span className="text-ink-muted">E-mail</span>
          <input
            id="email"
            type="email"
            autoComplete="username"
            required
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            className="h-11 rounded-control border border-line bg-sunken/60 px-3 text-base text-ink placeholder:text-ink-subtle"
          />
        </label>
        <label className="flex flex-col gap-1.5 text-sm">
          <span className="text-ink-muted">Password</span>
          <input
            id="password"
            type="password"
            autoComplete="current-password"
            required
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            className="h-11 rounded-control border border-line bg-sunken/60 px-3 text-base text-ink"
          />
        </label>
        {error ? (
          <p role="alert" className="flex items-center gap-2 text-sm text-malicious">
            <Icon name="warning" width={16} height={16} />
            {error}
          </p>
        ) : null}
        <button
          type="submit"
          disabled={busy || !email || !password}
          className="h-11 rounded-control bg-normal font-medium text-on-accent transition-opacity disabled:opacity-60"
        >
          {busy ? "Signing in…" : "Sign in"}
        </button>
      </form>
      {auth.backend === "mock" ? (
        <div className="mt-6 border-t border-line pt-5">
          <p className="text-sm text-ink-muted">Mock mode: no backend. Use a demo account:</p>
          <div className="mt-3 grid gap-2 sm:grid-cols-2">
            {DEMO_ACCOUNTS.map((a) => (
              <button
                key={a.email}
                type="button"
                onClick={() => {
                  setEmail(a.email);
                  setPassword(a.password);
                }}
                className="rounded-control border border-line bg-glass px-3 py-2 text-left text-sm hover:bg-glass-strong"
              >
                <span className="block font-medium capitalize">{a.user.role}</span>
                <span className="block truncate text-xs text-ink-subtle">
                  {a.email} / {a.password}
                </span>
              </button>
            ))}
          </div>
        </div>
      ) : null}
    </div>
  );
}
