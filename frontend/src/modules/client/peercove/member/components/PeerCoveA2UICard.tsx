"use client";

import React, { useEffect, useMemo } from "react";
import {
  A2UIProvider,
  A2UIRenderer,
  defaultTheme,
  initializeDefaultCatalog,
  useA2UIActions,
  type OnActionCallback,
  type Types,
} from "@a2ui/react/v0_8";
import "@a2ui/react/styles";

// Ensure the official @a2ui/react default component catalog is registered once.
let catalogInitialized = false;
function ensureA2UICatalog() {
  if (!catalogInitialized) {
    initializeDefaultCatalog();
    catalogInitialized = true;
  }
}

export interface PeerCoveA2UIAction {
  id: string;
  label: string;
  actionType:
    | "open_schedule_modal"
    | "start_breathing"
    | "open_mood_modal"
    | "open_journal_modal"
    | "call_helpline"
    | "send_prompt";
  primary?: boolean;
  payload?: Record<string, any>;
}

export interface PeerCoveA2UIMetric {
  label: string;
  value: string;
  tone?: "neutral" | "positive" | "warning" | "critical";
}

export interface PeerCoveA2UISurface {
  surfaceId: string;
  version?: string;
  cardType:
    | "crisis_emergency_card"
    | "peer_listener_match_card"
    | "somatic_grounding_card"
    | "wellbeing_trend_card"
    | "stepped_care_pathway_card"
    | "intake_check_in_card";
  title: string;
  subtitle: string;
  badges?: string[];
  metrics?: PeerCoveA2UIMetric[];
  actions?: PeerCoveA2UIAction[];
  /** Optional raw A2UI v0.8 ServerToClientMessage stream emitted directly by an agent. */
  a2uiMessages?: Types.ServerToClientMessage[];
}

interface PeerCoveA2UICardProps {
  surface: PeerCoveA2UISurface;
  onAction: (action: PeerCoveA2UIAction) => void;
}

export function resolveA2UISurfaceId(surface: PeerCoveA2UISurface): string {
  if (surface.a2uiMessages && surface.a2uiMessages.length > 0) {
    for (const msg of surface.a2uiMessages) {
      if (msg.beginRendering?.surfaceId) return msg.beginRendering.surfaceId;
      if (msg.surfaceUpdate?.surfaceId) return msg.surfaceUpdate.surfaceId;
    }
  }
  return surface.surfaceId;
}

export function resolveMatchedA2UIAction(
  surface: PeerCoveA2UISurface,
  userAction?: {
    name?: string;
    actionName?: string;
    context?: Record<string, unknown>;
  } | null,
): PeerCoveA2UIAction | null {
  if (!userAction) return null;

  const actionId =
    typeof userAction.context?.actionId === "string"
      ? userAction.context.actionId
      : undefined;
  const actionName = userAction.name ?? userAction.actionName;

  const matched =
    surface.actions?.find((a) => a.id === actionId) ??
    surface.actions?.find((a) => a.actionType === actionName);

  if (matched) return matched;

  const validActionTypes: ReadonlyArray<PeerCoveA2UIAction["actionType"]> = [
    "open_schedule_modal",
    "start_breathing",
    "open_mood_modal",
    "open_journal_modal",
    "call_helpline",
    "send_prompt",
  ];
  if (
    typeof actionName === "string" &&
    validActionTypes.includes(actionName as PeerCoveA2UIAction["actionType"])
  ) {
    return {
      id: actionId || actionName,
      label: actionName,
      actionType: actionName as PeerCoveA2UIAction["actionType"],
      payload: userAction.context as Record<string, any> | undefined,
    };
  }

  return null;
}

/**
 * Translates a PeerCoveA2UISurface payload into official A2UI v0.8 ServerToClientMessage[]
 * (surfaceUpdate + beginRendering) for @a2ui/react's MessageProcessor.
 */
export function buildA2UIMessagesFromSurface(
  surface: PeerCoveA2UISurface,
): Types.ServerToClientMessage[] {
  if (surface.a2uiMessages && surface.a2uiMessages.length > 0) {
    return surface.a2uiMessages;
  }

  const components: Types.ComponentInstance[] = [];
  const columnChildren: string[] = ["a2ui-title", "a2ui-subtitle"];

  components.push({
    id: "a2ui-title",
    component: {
      Text: {
        text: { literalString: surface.title || "" },
        usageHint: "h4",
      },
    },
  });

  components.push({
    id: "a2ui-subtitle",
    component: {
      Text: {
        text: { literalString: surface.subtitle || "" },
        usageHint: "body",
      },
    },
  });

  if (surface.badges && surface.badges.length > 0) {
    const badgeIds: string[] = [];
    surface.badges.forEach((badge, idx) => {
      const id = `a2ui-badge-${idx}`;
      badgeIds.push(id);
      components.push({
        id,
        component: {
          Text: {
            text: { literalString: `[${badge}]` },
            usageHint: "caption",
          },
        },
      });
    });
    components.push({
      id: "a2ui-badges-row",
      component: {
        Row: {
          children: { explicitList: badgeIds },
          distribution: "start",
          alignment: "center",
        },
      },
    });
    columnChildren.push("a2ui-badges-row");
  }

  if (surface.metrics && surface.metrics.length > 0) {
    const metricColIds: string[] = [];
    surface.metrics.forEach((metric, idx) => {
      const labelId = `a2ui-metric-lbl-${idx}`;
      const valId = `a2ui-metric-val-${idx}`;
      const colId = `a2ui-metric-col-${idx}`;
      metricColIds.push(colId);
      components.push(
        {
          id: labelId,
          component: {
            Text: {
              text: { literalString: metric.label },
              usageHint: "caption",
            },
          },
        },
        {
          id: valId,
          component: {
            Text: {
              text: { literalString: metric.value },
              usageHint: "h5",
            },
          },
        },
        {
          id: colId,
          component: {
            Column: {
              children: { explicitList: [labelId, valId] },
            },
          },
        },
      );
    });
    components.push({
      id: "a2ui-metrics-row",
      component: {
        Row: {
          children: { explicitList: metricColIds },
          distribution: "spaceBetween",
        },
      },
    });
    columnChildren.push("a2ui-metrics-row");
  }

  if (surface.actions && surface.actions.length > 0) {
    const buttonIds: string[] = [];
    surface.actions.forEach((action, idx) => {
      const labelId = `a2ui-btn-lbl-${idx}`;
      const btnId = `a2ui-btn-${idx}`;
      buttonIds.push(btnId);
      components.push(
        {
          id: labelId,
          component: {
            Text: {
              text: { literalString: action.label },
              usageHint: "body",
            },
          },
        },
        {
          id: btnId,
          component: {
            Button: {
              child: labelId,
              primary: Boolean(action.primary),
              action: {
                name: action.actionType,
                context: [
                  {
                    key: "actionId",
                    value: { literalString: action.id },
                  },
                ],
              },
            },
          },
        },
      );
    });
    components.push({
      id: "a2ui-actions-row",
      component: {
        Row: {
          children: { explicitList: buttonIds },
          distribution: "start",
        },
      },
    });
    columnChildren.push("a2ui-actions-row");
  }

  components.push(
    {
      id: "a2ui-root-col",
      component: {
        Column: {
          children: { explicitList: columnChildren },
          alignment: "stretch",
        },
      },
    },
    {
      id: "a2ui-root",
      component: {
        Card: {
          child: "a2ui-root-col",
        },
      },
    },
  );

  return [
    {
      surfaceUpdate: {
        surfaceId: surface.surfaceId,
        components,
      },
    },
    {
      beginRendering: {
        surfaceId: surface.surfaceId,
        root: "a2ui-root",
        styles: {
          primaryColor:
            surface.cardType === "crisis_emergency_card" ? "#e11d48" : "#236B54",
        },
      },
    },
  ];
}

function A2UISurfaceBridge({
  surfaceId,
  messages,
}: {
  surfaceId: string;
  messages: Types.ServerToClientMessage[];
}) {
  const { processMessages } = useA2UIActions();

  useEffect(() => {
    processMessages(messages);
  }, [messages, processMessages]);

  return (
    <A2UIRenderer
      surfaceId={surfaceId}
      className="w-full max-w-full text-xs sm:text-sm [&_.a2ui-row]:flex-wrap [&_.a2ui-row]:gap-2"
    />
  );
}

export function PeerCoveA2UICard({ surface, onAction }: PeerCoveA2UICardProps) {
  ensureA2UICatalog();

  const isCrisis = surface.cardType === "crisis_emergency_card";
  const effectiveSurfaceId = useMemo(() => resolveA2UISurfaceId(surface), [surface]);
  const messages = useMemo(() => buildA2UIMessagesFromSurface(surface), [surface]);

  const handleA2UIAction: OnActionCallback = (clientMsg) => {
    const userAction = clientMsg.userAction as
      | { name?: string; actionName?: string; context?: Record<string, unknown> }
      | undefined;
    const matched = resolveMatchedA2UIAction(surface, userAction);
    if (matched) {
      onAction(matched);
    }
  };

  return (
    <div
      data-a2ui-surface-id={effectiveSurfaceId}
      data-a2ui-card-type={surface.cardType}
      data-a2ui-renderer="a2ui-react-v0_8"
      className={`mt-3 w-full max-w-full overflow-x-auto rounded-2xl border p-2.5 sm:p-3 shadow-xs ${
        isCrisis
          ? "border-rose-500/40 bg-rose-500/5"
          : "border-emerald-500/25 bg-background/80"
      }`}
    >
      <A2UIProvider onAction={handleA2UIAction} theme={defaultTheme}>
        <A2UISurfaceBridge surfaceId={effectiveSurfaceId} messages={messages} />
      </A2UIProvider>
    </div>
  );
}
