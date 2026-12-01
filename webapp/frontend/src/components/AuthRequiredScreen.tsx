import { useT } from "../i18n/useT";
import { botDeepLink, openTelegramLink } from "../lib/constants";

/**
 * Full-screen state inside Telegram when the launch could not sign anyone in
 * and nothing can do it later: no session and no initData (a reply-keyboard
 * launch whose `?bt=` link was refused, or a dead stored session). Without it
 * every per-user request would 401 and the app would look empty.
 *
 * `/start` in the bot sends the main menu again with freshly signed keyboard
 * links, so the action opens the bot and closes the Mini App, landing the user
 * in the bot chat.
 */
export default function AuthRequiredScreen({ linkInvalid }: { linkInvalid: boolean }) {
  const t = useT();

  const openBot = () => {
    openTelegramLink(botDeepLink("app"));
    const tg = window.Telegram?.WebApp;
    // Let Telegram start opening the chat before the Mini App goes away.
    if (tg?.close) window.setTimeout(() => tg.close(), 300);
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
        {linkInvalid ? null : (
          <button
            type="button"
            onClick={() => window.location.reload()}
            className="tap-target mt-2 block w-full rounded-2xl border border-border px-4 py-2 text-sm font-semibold text-text"
          >
            {t("gate.authRetry")}
          </button>
        )}
      </div>
    </div>
  );
}
