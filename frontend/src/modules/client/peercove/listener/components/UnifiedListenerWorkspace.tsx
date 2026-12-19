"use client";

import { useState } from "react";
import { Headphones, Stethoscope } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  getDashboardRole,
  type DashboardRole,
} from "@/modules/client/peercove-dashboard/dashboard-data";
import { ListenerDashboardView } from "./ListenerDashboardView";
import { ClinicalDashboardView } from "@/modules/client/peercove/clinical/components/ClinicalDashboardView";

const CLINICAL_ROLE_IDS = new Set([
  "counsellor",
  "clinical-psychologist",
  "clinical_psychologist",
  "psychiatrist",
]);

export function UnifiedListenerWorkspace({
  listenerRole,
  activeRoleCode,
}: {
  listenerRole: DashboardRole;
  activeRoleCode?: string | null;
}) {
  const normalized = (activeRoleCode || "listener").toLowerCase();
  const isClinicalUser = CLINICAL_ROLE_IDS.has(normalized);
  const [mode, setMode] = useState<"peer" | "clinical">(
    isClinicalUser ? "clinical" : "peer",
  );

  const clinicalRole =
    getDashboardRole(isClinicalUser ? normalized : "counsellor") || listenerRole;

  return (
    <div className="space-y-4">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2.5 sm:gap-3 rounded-2xl border bg-card/70 px-3 sm:px-4 py-2.5">
        <div className="text-xs text-muted-foreground">
          Unified Provider Workspace ·{" "}
          <span className="font-semibold text-foreground">
            {isClinicalUser ? clinicalRole.title : listenerRole.title}
          </span>
        </div>
        <div className="inline-flex w-full sm:w-auto items-center gap-1.5 rounded-xl bg-muted/60 p-1">
          <Button
            type="button"
            size="sm"
            variant={mode === "peer" ? "default" : "ghost"}
            className="h-8 flex-1 sm:flex-none text-xs"
            onClick={() => setMode("peer")}
          >
            <Headphones className="size-3.5 mr-1.5" />
            Peer Listening
          </Button>
          <Button
            type="button"
            size="sm"
            variant={mode === "clinical" ? "default" : "ghost"}
            className="h-8 flex-1 sm:flex-none text-xs"
            onClick={() => setMode("clinical")}
          >
            <Stethoscope className="size-3.5 mr-1.5" />
            Tier 3 Clinical EMR
          </Button>
        </div>
      </div>

      {mode === "peer" ? (
        <ListenerDashboardView role={listenerRole} />
      ) : (
        <ClinicalDashboardView role={clinicalRole} />
      )}
    </div>
  );
}
