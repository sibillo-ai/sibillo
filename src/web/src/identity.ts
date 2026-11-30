// The household's identity provider (AUTH-003, AUTH-015, UX-050, ADR-0152).
import { useQuery } from "@tanstack/react-query";
import type { TFunction } from "i18next";
import { useTranslation } from "react-i18next";

import { ApiError, api, unwrap } from "./api/client";

export const IDENTITY_PROVIDER = ["identity-provider"] as const;
export const MY_IDENTITY = ["me", "identity"] as const;
// The page of the app the provider redirects to (ADR-0152, point 5).
export const REDIRECT_PATH = "/identity-sign-in";

/** The instance's identity provider: its name, `null` without one, `undefined` while loading. */
export function useIdentityProvider(): string | null | undefined {
  const query = useQuery({
    queryKey: IDENTITY_PROVIDER,
    queryFn: async () => unwrap(await api.GET("/auth/identity-provider")).name ?? null,
    staleTime: Infinity,
  });
  return query.data;
}

/** The provider's name, or a name for it while it is not known. */
export function useProviderName(): string {
  const { t } = useTranslation();
  return useIdentityProvider() ?? t("identity.genericName");
}

/** Go to the provider's sign-in page: the app comes back at `REDIRECT_PATH`. */
export function openProvider(authorizationUrl: string): void {
  window.location.assign(authorizationUrl);
}

/** What a failed request means to the person, with the provider's name; a sentence, so it starts with a capital. */
export function identityProblem(t: TFunction, error: unknown, name: string): string {
  const text = problemText(t, error, name);
  return text.charAt(0).toLocaleUpperCase() + text.slice(1);
}

function problemText(t: TFunction, error: unknown, name: string): string {
  if (error instanceof ApiError) {
    switch (error.code) {
      case "auth.invalid_credentials":
        return error.status === 403 ? t("identity.wrongPassword") : t("identity.notLinkedAccount", { name });
      case "auth.identity_sign_in_expired":
        return t("identity.expired");
      case "auth.identity_sign_in_failed":
        return t("identity.failed", { name });
      case "auth.identity_taken":
        return t("identity.taken", { name });
      case "auth.identity_provider_unavailable":
        return t("identity.unavailable", { name });
      case "auth.rate_limited":
        return t("signIn.rateLimited");
      case "resource.conflict":
        return t("identity.alreadyLinked");
      case "permission.denied":
        return t("identity.otherSession");
      default:
        break;
    }
  }
  return t("signIn.failed");
}
