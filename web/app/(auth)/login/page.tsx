"use client";

import {
  Suspense,
  useCallback,
  useEffect,
  useState,
  type FormEvent,
  type KeyboardEvent,
} from "react";
import { useRouter, useSearchParams } from "next/navigation";
import Link from "next/link";
import { useTranslation } from "react-i18next";
import { ArrowRight, Eye, EyeOff, Loader2 } from "lucide-react";

import { login, fetchAuthStatus, checkIsFirstUser } from "@/lib/auth";
import { normalizeVersionTag } from "@/lib/version";
import {
  inheritLoginHash,
  normalizeInternalReturnPath,
} from "@/shared/auth/return-url";

// An example value, not UI copy: the address is shown verbatim in every locale.
const USERNAME_PLACEHOLDER = "you@example.com";

function AuthClock() {
  const [time, setTime] = useState<string | null>(null);

  useEffect(() => {
    const update = () => {
      const now = new Date();
      setTime(
        `${String(now.getHours()).padStart(2, "0")}:${String(
          now.getMinutes(),
        ).padStart(2, "0")}`,
      );
    };
    update();
    const timer = window.setInterval(update, 30_000);
    return () => window.clearInterval(timer);
  }, []);

  return (
    <div className="auth-clock" aria-hidden="true">
      <span className="auth-clock-line" />
      <span className="auth-clock-dot" />
      <span>{time ?? ""}</span>
      <span className="auth-clock-line" />
    </div>
  );
}

function LoginPageContent() {
  const { t } = useTranslation();
  const router = useRouter();
  const searchParams = useSearchParams();
  const next = normalizeInternalReturnPath(searchParams.get("next"));
  const resolvedNext = useCallback(
    () =>
      inheritLoginHash(
        next,
        typeof window === "undefined" ? "" : window.location.hash,
      ),
    [next],
  );

  const registered = searchParams.get("registered") === "1";
  const version = normalizeVersionTag(process.env.NEXT_PUBLIC_APP_VERSION);

  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [capsLock, setCapsLock] = useState(false);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    // If already authenticated, skip login
    fetchAuthStatus().then((status) => {
      if (status?.authenticated) {
        router.replace(resolvedNext());
        return;
      }
      // No users registered yet — send straight to the registration page
      checkIsFirstUser().then((first) => {
        if (first) router.replace("/register");
      });
    });
  }, [router, resolvedNext]);

  const syncCapsLock = (event: KeyboardEvent<HTMLInputElement>) => {
    setCapsLock(event.getModifierState("CapsLock"));
  };

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setError("");
    setLoading(true);

    const result = await login(username, password);

    if (result.ok) {
      // A password an admin assigned is temporary by definition — send the
      // owner straight to the form rather than letting them settle in with it.
      router.replace(
        result.mustChangePassword ? "/profile?change=1" : resolvedNext(),
      );
    } else {
      setError(result.error ?? t("Login failed"));
      setLoading(false);
    }
  }

  return (
    <>
      <AuthClock />

      <div className="auth-panel">
        <header className="auth-brand">
          <h1 className="auth-wordmark">
            {"Deep"}
            <em>{"Tutor"}</em>
            <span className="text-[var(--primary)]">.</span>
          </h1>
          <div className="auth-rule" aria-hidden="true" />
        </header>

        <section className="auth-intro">
          <h2 className="auth-title">{t("Sign in")}</h2>
          <p className="auth-sub">{t("Sign in to your account")}</p>
        </section>

        <form onSubmit={handleSubmit}>
          {registered && (
            <p className="auth-notice" role="status">
              {t("Account created! Sign in to continue.")}
            </p>
          )}

          {error && (
            <p className="auth-error" role="alert">
              {error}
            </p>
          )}

          <div className="auth-field-block">
            <label htmlFor="username" className="auth-label">
              {t("Email or username")}
            </label>
            <input
              id="username"
              type="text"
              autoComplete="username"
              autoCapitalize="none"
              spellCheck={false}
              required
              value={username}
              onChange={(e) => setUsername(e.target.value)}
              className="auth-field"
              placeholder={USERNAME_PLACEHOLDER}
            />
          </div>

          <div className="auth-field-block">
            <label htmlFor="password" className="auth-label">
              {t("Password")}
            </label>
            <div className="auth-field-wrap">
              <input
                id="password"
                type={showPassword ? "text" : "password"}
                autoComplete="current-password"
                required
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                onKeyDown={syncCapsLock}
                onKeyUp={syncCapsLock}
                onBlur={() => setCapsLock(false)}
                className="auth-field has-reveal"
                placeholder="••••••••"
              />
              <button
                type="button"
                className="auth-reveal"
                aria-label={
                  showPassword ? t("Hide password") : t("Show password")
                }
                aria-pressed={showPassword}
                onClick={() => setShowPassword((visible) => !visible)}
              >
                {showPassword ? (
                  <EyeOff aria-hidden="true" />
                ) : (
                  <Eye aria-hidden="true" />
                )}
              </button>
            </div>
            {capsLock && (
              <p className="auth-hint" role="status">
                {t("Caps Lock is on.")}
              </p>
            )}
          </div>

          <button type="submit" disabled={loading} className="auth-submit">
            <span>{loading ? t("Signing in…") : t("Sign in")}</span>
            {loading ? (
              <Loader2 className="animate-spin" aria-hidden="true" />
            ) : (
              <ArrowRight aria-hidden="true" />
            )}
          </button>
        </form>

        <p className="auth-alt">
          {t("Don't have an account?")}{" "}
          <Link href="/register">
            {t("Create one")}
            <ArrowRight aria-hidden="true" />
          </Link>
        </p>

        <p className="auth-version">
          {version ?? t("DeepTutor · Agent-Native Learning")}
        </p>
      </div>
    </>
  );
}

export default function LoginPage() {
  const { t } = useTranslation();
  return (
    <Suspense
      fallback={
        <div className="text-center text-sm text-[var(--muted-foreground)]">
          {t("Loading sign in...")}
        </div>
      }
    >
      <LoginPageContent />
    </Suspense>
  );
}
