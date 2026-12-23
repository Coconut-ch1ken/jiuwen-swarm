/**
 * Pure, DOM-free presentation helpers for Cockpit Model Pool & Login Settings.
 * Unit-tested directly via Node + esbuild in `cockpitDay5.test.mjs`.
 */
import type {
  ModelProviderId,
  ModelProvidersSnapshot,
  ModelProviderStatus,
} from './cockpitApi';

export interface ProviderBadgeSpec {
  label: string;
  tone: 'ready' | 'info' | 'warn' | 'muted';
}

export function providerDisplayTitle(provider: ModelProviderId): string {
  return provider === 'gemini' ? 'Google / Gemini' : 'OpenAI / Codex';
}

export function isProviderOAuthEnabled(status: ModelProviderStatus | null | undefined): boolean {
  return status?.oauth_enabled !== false;
}

export function providerBadgeSpec(status: ModelProviderStatus | null | undefined): ProviderBadgeSpec {
  if (!status) {
    return { label: 'Checking…', tone: 'muted' };
  }
  if (status.quota_status === 'depleted') {
    return { label: 'Quota Depleted', tone: 'warn' };
  }
  if (status.state === 'ready' || status.logged_in) {
    return { label: 'Connected', tone: 'ready' };
  }
  if (status.state === 'signing_in') {
    return { label: 'Signing In…', tone: 'info' };
  }
  if (status.state === 'cli_missing') {
    return { label: 'CLI Not Installed', tone: 'warn' };
  }
  return { label: 'Not Signed In', tone: 'muted' };
}

export function defaultModelForProvider(
  snapshot: ModelProvidersSnapshot | null,
  provider: ModelProviderId,
): string {
  if (snapshot) {
    if (snapshot.routing?.default_provider === provider && snapshot.routing?.default_model) {
      return snapshot.routing.default_model;
    }
    const list = snapshot.providers?.[provider]?.models ?? [];
    if (list.length > 0) return list[0];
  }
  return provider === 'gemini' ? 'gemini-3.1-pro-preview' : 'gpt-6.2-sol';
}

export function activePoolSummary(snapshot: ModelProvidersSnapshot | null): {
  readyCount: number;
  totalCount: number;
  activeProvider: ModelProviderId;
  activeModel: string;
  activeReady: boolean;
  pillText: string;
} {
  if (!snapshot) {
    return {
      readyCount: 0,
      totalCount: 2,
      activeProvider: 'codex',
      activeModel: 'gpt-6.2-sol',
      activeReady: false,
      pillText: 'Settings',
    };
  }
  const activeProvider = snapshot.summary?.active_default_provider ?? snapshot.routing?.default_provider ?? 'codex';
  const activeModel = snapshot.summary?.active_default_model ?? snapshot.routing?.default_model ?? defaultModelForProvider(snapshot, activeProvider);
  const activeSt = snapshot.providers?.[activeProvider];
  const activeReady = Boolean(activeSt && (activeSt.state === 'ready' || activeSt.logged_in));
  const readyCount = snapshot.summary?.ready_count ?? 0;
  const totalCount = snapshot.summary?.total_count ?? 2;
  return {
    readyCount,
    totalCount,
    activeProvider,
    activeModel,
    activeReady,
    pillText: activeReady ? `${activeProvider === 'gemini' ? 'Gemini' : 'Codex'}` : 'Sign In',
  };
}

export function providerErrorHint(code: unknown, provider: ModelProviderId): string | null {
  if (!code) return null;
  const clean = typeof code === 'string'
    ? code.trim()
    : Array.isArray(code)
      ? code.map((item) => (item && typeof item === 'object' && 'msg' in item ? String((item as Record<string, unknown>).msg) : String(item))).join('; ').trim()
      : typeof code === 'object'
        ? String((code as Record<string, unknown>).message ?? (code as Record<string, unknown>).detail ?? JSON.stringify(code)).trim()
        : String(code).trim();
  if (!clean) return null;
  if (clean === 'CLI_NOT_INSTALLED') {
    return provider === 'gemini'
      ? 'Gemini CLI is not installed on this server yet (`npm install -g @google/gemini-cli`).'
      : 'Codex CLI is not installed on this server.';
  }
  if (clean === 'AUTH_REQUIRED') {
    return `Sign in to ${providerDisplayTitle(provider)} before running Software Factory.`;
  }
  if (clean === 'QUOTA_DEPLETED') {
    const other = provider === 'gemini' ? 'OpenAI / Codex' : 'Google / Gemini';
    return `This account hit its usage quota. Switch to ${other} or replenish quota.`;
  }
  if (clean === 'INVALID_API_KEY') {
    return 'API key looks invalid (must be at least 10 characters with no spaces).';
  }
  if (clean === 'INVALID_AUTH_CODE') {
    return 'Paste the authorization code or full callback link from your Google sign-in tab.';
  }
  if (clean === 'NO_ACTIVE_LOGIN') {
    return 'Sign-in session expired. Click Sign In again to get a fresh link.';
  }
  if (clean === 'OAUTH_URL_NOT_AVAILABLE') {
    return 'Could not obtain a browser sign-in link from the CLI. Try again or use a Gemini API Key.';
  }
  if (clean === 'OAUTH_DISABLED') {
    return 'Google OAuth sign-in is disabled by shared-host policy (set FACTORY_GEMINI_ALLOW_OAUTH=1 on the server to enable). Sign in with a Gemini API Key instead.';
  }
  if (clean === 'LOGIN_EXPIRED') {
    return 'Sign-in session timed out after 5 minutes. Click Sign In again to get a fresh link.';
  }
  if (clean === 'OAUTH_LOGIN_FAILED') {
    return 'Google sign-in did not complete. Check the authorization code and try again, or use a Gemini API Key.';
  }
  if (clean === 'INVALID_MODEL') {
    return 'Selected model identifier is invalid. Choose a model from the dropdown.';
  }
  return clean;
}
