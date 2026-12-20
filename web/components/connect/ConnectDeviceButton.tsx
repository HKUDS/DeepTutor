"use client";

import dynamic from "next/dynamic";
import { useState } from "react";
import { Smartphone } from "lucide-react";
import { useTranslation } from "react-i18next";
import Tooltip from "@/shared/ui/Tooltip";

const ConnectDeviceModal = dynamic(
  () => import("./ConnectDeviceModal").then((mod) => mod.ConnectDeviceModal),
  { ssr: false },
);

interface ConnectDeviceButtonProps {
  collapsed?: boolean;
  variant?: "menu" | "footerIcon" | "railIcon";
}

export function ConnectDeviceButton({
  collapsed = false,
  variant = "menu",
}: ConnectDeviceButtonProps) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);

  const trigger =
    variant === "footerIcon" ? (
      <Tooltip label={t("Connect phone or iPad")} side="top">
        <button
          type="button"
          data-testid="sidebar-connect-device-button"
          onClick={() => setOpen(true)}
          aria-label={t("Connect phone or iPad")}
          className="dt-sidebar-settings"
        >
          <Smartphone size={17} strokeWidth={1.65} />
        </button>
      </Tooltip>
    ) : variant === "railIcon" ? (
      <Tooltip label={t("Connect phone or iPad")} side="right">
        <button
          type="button"
          data-testid="sidebar-connect-device-button"
          onClick={() => setOpen(true)}
          aria-label={t("Connect phone or iPad")}
          className="dt-nav-icon"
        >
          <Smartphone size={17} strokeWidth={1.6} />
        </button>
      </Tooltip>
    ) : collapsed ? (
    <Tooltip label={t("Connect phone or iPad")} side="right">
      <button
        type="button"
        data-testid="menu-connect-device-button"
        onClick={() => setOpen(true)}
        aria-label={t("Connect phone or iPad")}
        className="rounded-lg p-2 text-[var(--muted-foreground)] transition-colors hover:bg-[var(--background)]/50 hover:text-[var(--foreground)]"
      >
        <Smartphone size={17} strokeWidth={1.8} />
      </button>
    </Tooltip>
  ) : (
    <Tooltip label={t("Connect phone or iPad")} as="div" className="w-full" side="right">
      <button
        type="button"
        data-testid="menu-connect-device-button"
        onClick={() => setOpen(true)}
        className="flex w-full items-center gap-2.5 rounded-lg px-3 py-2 text-[13.5px] text-[var(--muted-foreground)] transition-colors hover:bg-[var(--background)]/50 hover:text-[var(--foreground)]"
      >
        <Smartphone size={16} strokeWidth={1.8} className="shrink-0" />
        <span className="truncate">{t("Connect phone or iPad")}</span>
      </button>
    </Tooltip>
  );

  return (
    <>
      {trigger}
      {open ? <ConnectDeviceModal isOpen onClose={() => setOpen(false)} /> : null}
    </>
  );
}
