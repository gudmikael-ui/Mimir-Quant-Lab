"use client";

import { useEffect, useState, type FormEvent } from "react";
import { lockPrivateApi, unlockPrivateApi } from "@/lib/api";
import { useStore } from "@/store/useStore";

export function PrivateApiAccess() {
  const [unlocked, setUnlocked] = useState(false);
  const [show, setShow] = useState(false);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    const markLocked = () => {
      setUnlocked(false);
      setShow(true);
    };
    window.addEventListener("mimir-api-locked", markLocked);
    return () => window.removeEventListener("mimir-api-locked", markLocked);
  }, []);

  async function unlock(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const token = (new FormData(form).get("token") as string).trim();
    form.reset();
    setPending(true);
    setError("");
    try {
      await unlockPrivateApi(token);
      setUnlocked(true);
      setShow(false);
      void useStore.getState().loadSkills();
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Could not unlock the API.");
    } finally {
      setPending(false);
    }
  }

  return (
    <div className="relative shrink-0">
      <button
        type="button"
        className="rounded border border-[var(--border)] px-2 py-1 text-[10px]"
        aria-expanded={show}
        onClick={() => {
          if (unlocked) {
            lockPrivateApi();
            setUnlocked(false);
          } else {
            setShow(!show);
          }
        }}
      >
        {unlocked ? "Lock API" : "Unlock API"}
      </button>
      {show && (
        <form onSubmit={unlock} className="absolute right-0 top-full z-50 mt-1 w-52 space-y-2 rounded border border-[var(--border)] bg-[var(--surface)] p-3 text-xs">
          <label className="block">
            Private API token
            <input name="token" type="password" autoComplete="off" required minLength={32}
              className="mt-1 block w-full rounded border border-[var(--border)] px-2 py-1 text-base" />
          </label>
          <button type="submit" disabled={pending} className="rounded bg-[var(--accent)] px-2 py-1 text-white">
            {pending ? "Verifying…" : "Unlock"}
          </button>
          {error && <div role="alert">{error}</div>}
        </form>
      )}
    </div>
  );
}
