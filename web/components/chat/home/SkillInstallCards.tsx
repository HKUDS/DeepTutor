"use client";

import { memo, useEffect, useState } from "react";
import { Check, Download, Loader2, Wand2 } from "lucide-react";
import { useTranslation } from "react-i18next";

import { installOfferedSkill, type SkillInstallOffer } from "@/lib/skill-install";
import { listSkills } from "@/lib/skills-api";
import { ResourceCard, ResourceCardButton } from "./ResourceCard";

const SKIPPED_SHOWN = 3;

function SkillInstallCard({ offer }: { offer: SkillInstallOffer }) {
  const { t } = useTranslation();
  const [state, setState] = useState<"new" | "exists" | "installed">("new");
  const [busy, setBusy] = useState(false);
  const [enabledHere, setEnabledHere] = useState(false);
  const [error, setError] = useState("");

  // Also covers a reloaded conversation, where the skill may be there already.
  useEffect(() => {
    let alive = true;
    listSkills()
      .then((skills) => {
        const taken = skills.some(
          (skill) => skill.name === offer.name && skill.source === "user",
        );
        if (alive && taken)
          setState((current) => (current === "new" ? "exists" : current));
      })
      .catch(() => {
        // Unknown is fine: installing reports a taken name itself.
      });
    return () => {
      alive = false;
    };
  }, [offer.name]);

  const install = async () => {
    setBusy(true);
    setError("");
    try {
      const result = await installOfferedSkill(offer, state === "exists");
      if (result === "exists") setState("exists");
      else {
        setEnabledHere(result.addedToWorkspace);
        setState("installed");
      }
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setBusy(false);
    }
  };

  const skipped = offer.skipped.slice(0, SKIPPED_SHOWN).join(", ");
  const more = offer.skipped.length - SKIPPED_SHOWN;
  return (
    <ResourceCard
      icon={Wand2}
      kind={t("Skill")}
      title={offer.name}
      summary={offer.description}
      error={error}
      meta={
        <>
          <span>{t("{{count}} files", { count: offer.fileCount })}</span>
          {offer.scriptCount ? (
            <span>{t("Includes scripts, which can be read but not run directly")}</span>
          ) : null}
          {skipped ? (
            <span title={offer.skipped.join("\n")}>
              {t("Not included: {{files}}", {
                files: more > 0 ? `${skipped} +${more}` : skipped,
              })}
            </span>
          ) : null}
          {state === "exists" ? (
            <span>{t("You already have a skill with this name")}</span>
          ) : null}
          {enabledHere ? <span>{t("Also enabled in this workspace")}</span> : null}
        </>
      }
      actions={
        state === "installed" ? (
          <span
            role="status"
            className="inline-flex items-center gap-1.5 px-2 py-1.5 text-[11.5px] font-medium text-[var(--primary)]"
          >
            <Check size={13} strokeWidth={2.2} aria-hidden />
            {t("Installed")}
          </span>
        ) : (
          <ResourceCardButton
            quiet={state === "exists"}
            disabled={busy}
            aria-busy={busy}
            onClick={() => void install()}
          >
            {busy ? (
              <Loader2 size={12} className="animate-spin" aria-hidden />
            ) : (
              <Download size={12} aria-hidden />
            )}
            {state === "exists" ? t("Replace") : t("Install")}
          </ResourceCardButton>
        )
      }
    />
  );
}

export const SkillInstallCards = memo(function SkillInstallCards({
  offers,
}: {
  offers: SkillInstallOffer[];
}) {
  return (
    <div className="mt-3 flex flex-col gap-2.5">
      {offers.map((offer) => (
        <SkillInstallCard key={`${offer.attachmentId}/${offer.folder}`} offer={offer} />
      ))}
    </div>
  );
});
