import { redirect } from "@/i18n/navigation";
import { getLocale } from "next-intl/server";

export default async function PsychiatristRedirectPage() {
  const locale = await getLocale();
  redirect({ href: "/peercove/listener", locale });
}
