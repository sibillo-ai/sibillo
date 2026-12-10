// Where the identity provider redirects, to sign in or to link an identity (UX-050, AUTH-003, AUTH-015, ADR-0152).
import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import type { TFunction } from "i18next";
import { useTranslation } from "react-i18next";
import { useNavigate, useSearchParams } from "react-router";

import { api, unwrap, type Schemas, type User } from "../api/client";
import { MY_IDENTITY, identityProblem, useProviderName } from "../identity";
import { useNotify } from "../notices";
import { ME } from "../session";
import { sessionName } from "../platform";
import { Button, Notice } from "../ui";
import { Frame } from "./SignIn";

// The session is named by the browser and the system, such as "Chrome on Linux" (DEV-008).
const deviceName = (t: TFunction) => sessionName(t, navigator.userAgent).slice(0, 100);

/**
 * Sends what the redirect carried to the API, once: a sign-in opens a cookie session and shows the app, a link
 * goes back to the user's settings. A failure says why, with the way back (UX-050).
 */
export function IdentitySignIn({ signedIn }: { signedIn: boolean }) {
  const { t } = useTranslation();
  const [search] = useSearchParams();
  const navigate = useNavigate();
  const queries = useQueryClient();
  const notify = useNotify();
  const name = useProviderName();
  const started = useRef(false);
  const [failure, setFailure] = useState<unknown>(null);

  useEffect(() => {
    // Once, even when React runs effects twice: a sign-in is used once.
    if (started.current) return;
    started.current = true;
    void (async () => {
      try {
        const body: Schemas["CompleteIdentitySignInRequest"] = {
          state: search.get("state") ?? "-",
          device_name: deviceName(t),
          session_delivery: "cookie",
        };
        for (const key of ["code", "iss", "error", "error_description"] as const) {
          const found = search.get(key);
          if (found) body[key] = found;
        }
        const result = unwrap(await api.POST("/auth/identity-provider/complete", { body }));
        if ("user" in result) {
          queries.setQueryData(ME, result.user as User);
          await navigate("/", { replace: true });
          return;
        }
        queries.setQueryData(MY_IDENTITY, result);
        notify({ kind: "info", title: t("identity.linkedNotice", { name: result.provider ?? name }) });
        await navigate("/settings?section=security", { replace: true });
      } catch (error) {
        setFailure(error ?? new Error("failed"));
      }
    })();
  }, [search, navigate, queries, notify, name, t]);

  const back = () => void navigate(signedIn ? "/settings?section=security" : "/", { replace: true });
  return (
    <Frame title={t("identity.completingTitle", { name })} subtitle={t("identity.completingSubtitle")}>
      <div className="flex w-full flex-col gap-4">
        {failure === null ? (
          <Notice role="status">{t("identity.completing", { name })}</Notice>
        ) : (
          <>
            <Notice tone="error">{identityProblem(t, failure, name)}</Notice>
            <Button block onClick={back}>
              {signedIn ? t("identity.backToSettings") : t("identity.backToSignIn")}
            </Button>
          </>
        )}
      </div>
    </Frame>
  );
}
