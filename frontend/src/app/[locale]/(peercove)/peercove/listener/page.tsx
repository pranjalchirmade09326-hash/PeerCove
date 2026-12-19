import { PeerCoveRoleDashboard } from "@/modules/client/peercove-dashboard/PeerCovePortal";
import { getServerSession } from "@/modules/server/auth/get-session";
import { enforcePeerCoveRoleAccess } from "@/modules/server/peercove/role-guard";
import { loadRoleOverviewData } from "@/modules/server/peercove/role-dashboards";

export default async function ListenerOverviewPage() {
  await enforcePeerCoveRoleAccess("listener");
  const session = await getServerSession();
  const activeRoleCode =
    (session?.user as { role?: string | null } | undefined)?.role ||
    session?.session?.activeRole ||
    "listener";
  const overviewData = await loadRoleOverviewData("listener");
  return (
    <PeerCoveRoleDashboard
      roleId="listener"
      overviewData={overviewData}
      activeRoleCode={activeRoleCode}
    />
  );
}
