// Sign-in. In production the AMC's identity provider (OIDC, authorization code + PKCE) issues the
// access token; the demo uses short-lived tokens for built-in demo users. Tokens live in
// sessionStorage only (never localStorage), so closing the tab signs the user out.
import { UserManager, WebStorageStateStore } from "oidc-client-ts";
import type { PublicConfig } from "./types";

const DEV_KEY = "shadowpf.devToken";
let manager: UserManager | null = null;
let mode: PublicConfig["auth_mode"] | null = null;
const listeners = new Set<() => void>();

export function onAuthChange(fn: () => void): () => void {
  listeners.add(fn);
  return () => listeners.delete(fn);
}
const emit = () => listeners.forEach((fn) => fn());

export async function loadConfig(): Promise<PublicConfig> {
  const res = await fetch("/api/v1/config", { headers: { Accept: "application/json" } });
  if (!res.ok) throw new Error("The server is not reachable.");
  const cfg = (await res.json()) as PublicConfig;
  mode = cfg.auth_mode;
  // A demo token left over from before the server moved to single sign-on is worthless: drop it.
  if (cfg.auth_mode !== "dev" && sessionStorage.getItem(DEV_KEY)) {
    sessionStorage.removeItem(DEV_KEY);
    emit();
  }
  if (cfg.auth_mode === "oidc" && cfg.oidc) {
    manager = new UserManager({
      authority: cfg.oidc.issuer,
      client_id: cfg.oidc.client_id,
      redirect_uri: `${window.location.origin}/auth/callback`,
      post_logout_redirect_uri: window.location.origin,
      response_type: "code",
      scope: "openid profile email",
      userStore: new WebStorageStateStore({ store: window.sessionStorage }),
      automaticSilentRenew: true,
    });
    manager.events.addUserLoaded(emit);
    manager.events.addUserSignedOut(emit);
  }
  return cfg;
}

export async function getToken(): Promise<string | null> {
  if (mode === "oidc" && manager) {
    const user = await manager.getUser();
    return user && !user.expired ? user.access_token : null;
  }
  return sessionStorage.getItem(DEV_KEY);
}

export async function devSignIn(subject: string): Promise<void> {
  const res = await fetch("/api/v1/dev/token", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ subject }),
  });
  if (!res.ok) throw new Error("That demo user is not available.");
  const body = (await res.json()) as { access_token: string };
  sessionStorage.setItem(DEV_KEY, body.access_token);
  emit();
}

export async function oidcSignIn(): Promise<void> {
  // Come back to where the user was going, never to the sign-in page itself.
  const here = window.location.pathname;
  await manager?.signinRedirect({ state: here.startsWith("/signin") || here.startsWith("/auth/") ? "/" : here });
}

export async function completeOidcSignIn(): Promise<string> {
  const user = await manager?.signinRedirectCallback();
  emit();
  return typeof user?.state === "string" ? user.state : "/";
}

/** Forget a session the server no longer accepts, without a round trip to the identity provider. */
export async function forgetSession(): Promise<void> {
  sessionStorage.removeItem(DEV_KEY);
  await manager?.removeUser();
  emit();
}

export async function signOut(): Promise<void> {
  sessionStorage.removeItem(DEV_KEY);
  if (mode === "oidc" && manager) {
    // Pass the ID token so the identity provider ends its session without asking "Do you want to log out?".
    const user = await manager.getUser();
    await manager.removeUser();
    emit();
    await manager.signoutRedirect({ id_token_hint: user?.id_token }).catch(() => undefined);
    return;
  }
  emit();
}
