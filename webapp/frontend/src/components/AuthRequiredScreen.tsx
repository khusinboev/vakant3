import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";

import { retryBotLink } from "../hooks/useTelegramAuth";
import { useT } from "../i18n/useT";
import { botDeepLink, openTelegramLink } from "../lib/constants";
import type { BootFailure } from "../store/auth";

/**
 * Full-screen state inside Telegram when the launch could not sign anyone in
 * and nothing can do it later: no session and no initData (a reply-keyboard
 * launch whose `?bt=` link was refused, or a dead stored session). Without it
 * every per-user request would 401 and the app would look empty.
 *
 * `/start` in the bot sends the main menu again with freshly signed keyboard
 * links, so the main action opens the bot and closes the Mini App, landing the
 * user in the bot chat. "Try again" appears only after a transient link
 * exchange failure and re-posts that link in place: a reload would have no
 * link left (it leaves the URL at launch), so it is not offered otherwise.
 */
export default function AuthRequiredScreen({ failure }: { failure: BootFailure }) {
  const t = useT();
  const queryClient = useQueryClient();
  const [retrying, setRetrying] = useState(false);
  const linkInvalid = failure === "link_invalid";

  const openBot = () => {
    openTelegramLink(botDeepLink("app"));
    const tg = window.Telegram?.WebApp;
    // Let Telegram start opening the chat before the Mini App goes away.
    if (tg?.close) window.setTimeout(() => tg.close(), 300);
  };

  const retry = async () => {
    setRetrying(true);
    try {
      await retryBotLink(queryClient);
    } finally {
      setRetrying(false);
    }
  };

  return (
    <div className="mx-auto mt-6 max-w-xl px-4">
      <div className="card p-5 text-center">
        <p className="text-base font-semibold text-text">
          {t(linkInvalid ? "gate.authLinkTitle" : "gate.authFailedTitle")}
        </p>
        <p className="mt-2 text-sm text-muted">
          {t(linkInvalid ? "gate.authLinkBody" : "gate.authFailedBody")}
        </p>
        <button
          type="button"
          onClick={openBot}
          className="tap-target mt-4 block w-full rounded-2xl bg-primary px-4 py-2 text-sm font-semibold text-primaryFg"
        >
          {t("gate.botStartAction")}
        </button>
        {failure === "link_retry" ? (
          <button
            type="button"
            onClick={retry}
            disabled={retrying}
            className="tap-target mt-2 block w-full rounded-2xl border border-border px-4 py-2 text-sm font-semibold text-text disabled:opacity-60"
          >
            {retrying ? t("gate.checking") : t("gate.authRetry")}
          </button>
        ) : null}
      </div>
    </div>
  );
}
