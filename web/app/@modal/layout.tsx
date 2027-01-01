import SettingsSlot from "@/components/settings/SettingsSlot";

export default function ModalLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return <SettingsSlot>{children}</SettingsSlot>;
}
